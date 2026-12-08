// 監控後台的最小替身（只給前端測試用）：照技術長定的 e2e v2 API 規格，只存密文。
// 套用跟 Worker 一樣的 CSP header、__CSP_NONCE__ 替換和 roster 注入。
//
// 單獨跑：INGEST_TOKEN=t1 VIEW_TOKEN=t2 PORT=8788 node office/test/dashboard_stub_server.mjs
// 也可以由 dashboard_test.mjs 用 DASHBOARD_STUB=1 自動啟動。
import http from "node:http";
import { randomBytes, timingSafeEqual } from "node:crypto";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import path from "node:path";
import { MAX_BLOB_CHARS } from "../src/limits.js";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const SRC = path.join(HERE, "..", "src");
const SID_RE = /^[0-9a-f]{32}$/;
const B64URL_RE = /^[A-Za-z0-9_-]+$/;
const E2E_MIN_RAW = 1 + 32 + 12 + 16; // e2e v2：0x02 ‖ e_pk(32) ‖ nonce(12) ‖ ct ‖ tag(16)
// 跟 Worker 一樣只收 e2e v2 的 blob：base64url 無 padding、版本 byte 0x02、raw ≥ 61 bytes、≤ MAX_BLOB_CHARS 字元
const blobOk = b => {
  if (typeof b !== "string" || !B64URL_RE.test(b) || b.length > MAX_BLOB_CHARS || b.length % 4 === 1) return false;
  const raw = Buffer.from(b, "base64url");
  return raw.length >= E2E_MIN_RAW && raw[0] === 0x02;
};

const csp = n => `default-src 'none'; script-src 'nonce-${n}'; style-src 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; base-uri 'none'; form-action 'self'; frame-ancestors 'none'`;
const clamp = (v, def, lo, hi) => { const n = Number(v); return Number.isFinite(n) && v !== null && v !== "" ? Math.min(Math.max(Math.trunc(n), lo), hi) : def; };
const same = (a, b) => { const x = Buffer.from(String(a)), y = Buffer.from(String(b)); return x.length === y.length && timingSafeEqual(x, y); };

// 測試用的控制項（只有替身有，真的 Worker 沒有）：
//   setRetention(d)  /api/sessions、/api/overview 回的 retention_days
//   setMaxPer(n)     把 per 再壓到 n（模擬「新事件超過 per 筆」→ reset=true）
//   setBudget(bytes) 模擬回應總大小上限（放不下的對話只回最新幾筆 + reset，預算用完的 skipped=true）
//   setUsage(u)      /api/sessions、/api/overview 回的 usage（免費方案每日容量）；undefined = 不回這個欄位（像舊 Worker），null = 回 null
export function startStub({ port = 0, host = "127.0.0.1", ingestToken, viewToken, retentionDays = 30 } = {}) {
  const rows = []; // { id, ts, sid, blob }
  let nextId = 1;
  const ctl = { retention: retentionDays, maxPer: 300, budget: Infinity, usage: undefined };
  const withUsage = obj => (ctl.usage === undefined ? obj : { ...obj, usage: ctl.usage });
  const overviewLog = []; // 每次 /api/overview 的 { url, sessions: [{ sid, reset, skipped, n_events }] }
  const send = (res, status, obj, headers = {}) => {
    res.writeHead(status, { "content-type": "application/json; charset=utf-8", "cache-control": "no-store", ...headers });
    res.end(JSON.stringify(obj));
  };
  const sessionsSummary = () => {
    const m = new Map();
    for (const r of rows) {
      const s = m.get(r.sid) || { sid: r.sid, first_ts: r.ts, last_ts: r.ts, n: 0 };
      s.first_ts = Math.min(s.first_ts, r.ts); s.last_ts = Math.max(s.last_ts, r.ts); s.n++;
      m.set(r.sid, s);
    }
    return [...m.values()].sort((a, b) => b.last_ts - a.last_ts);
  };
  const pub = r => ({ id: r.id, ts: r.ts, blob: r.blob });

  const server = http.createServer(async (req, res) => {
    const url = new URL(req.url, `http://${req.headers.host}`);
    if (url.pathname === "/favicon.ico") { res.writeHead(204); return res.end(); }

    if (url.pathname === "/ingest") {
      if (req.method !== "POST") return send(res, 405, { error: "use POST" });
      if (!same(req.headers.authorization || "", `Bearer ${ingestToken}`)) return send(res, 401, { error: "unauthorized" });
      let body = "";
      for await (const c of req) body += c;
      let data;
      try { data = JSON.parse(body); } catch { return send(res, 400, { error: "bad json" }); }
      const evs = data && Array.isArray(data.events) ? data.events : null;
      const ok = evs && evs.length > 0 && evs.length <= 100 && evs.every(e => e && typeof e === "object" && !Array.isArray(e)
        && Object.keys(e).sort().join(",") === "blob,sid,ts" && Number.isSafeInteger(e.ts) && e.ts > 0
        && typeof e.sid === "string" && SID_RE.test(e.sid) && blobOk(e.blob));
      if (!ok) return send(res, 400, { error: "bad events" });
      for (const e of evs) rows.push({ id: nextId++, ts: e.ts, sid: e.sid, blob: e.blob });
      return send(res, 200, { ok: true, n: evs.length });
    }

    const k = url.searchParams.get("k");
    const cookie = ((req.headers.cookie || "").match(/(?:^|;\s*)office_k=([^;]+)/) || [])[1];
    const authed = (k && same(k, viewToken)) || (cookie && same(decodeURIComponent(cookie), viewToken));

    if (url.pathname === "/") {
      if (!authed) { res.writeHead(401, { "content-type": "text/html; charset=utf-8" }); return res.end("<!doctype html><title>login</title><p>login required</p>"); }
      if (k) { res.writeHead(302, { location: "/", "set-cookie": `office_k=${encodeURIComponent(k)}; Path=/; Max-Age=3600; HttpOnly; SameSite=Lax` }); return res.end(); }
      const nonce = randomBytes(16).toString("base64");
      const roster = readFileSync(path.join(SRC, "roster.json"), "utf8");
      const page = readFileSync(path.join(SRC, "dashboard.html"), "utf8")
        .replaceAll("__CSP_NONCE__", nonce)
        .replace("/*__OFFICE_CONFIG__*/", () => `window.OFFICE_ROSTER=${JSON.stringify(JSON.parse(roster)).replace(/</g, "\\u003c")};`);
      res.writeHead(200, { "content-type": "text/html; charset=utf-8", "cache-control": "no-store", "content-security-policy": csp(nonce),
        "referrer-policy": "no-referrer", "x-content-type-options": "nosniff" });
      return res.end(page);
    }

    if (!authed) return send(res, 401, { error: "unauthorized" });
    if (url.pathname === "/api/sessions") {
      const since = clamp(url.searchParams.get("since"), 0, 0, Number.MAX_SAFE_INTEGER);
      const limit = clamp(url.searchParams.get("limit"), 50, 1, 200);
      return send(res, 200, withUsage({ sessions: sessionsSummary().filter(s => s.last_ts > since).slice(0, limit), retention_days: ctl.retention }));
    }
    if (url.pathname === "/api/overview") {
      const hours = clamp(url.searchParams.get("hours"), 24, 1, 336);
      const per = Math.min(clamp(url.searchParams.get("per"), 300, 1, 300), ctl.maxPer);
      // after=<sid>:<id>,...（最多 24 組；格式不對的那組忽略）
      const after = new Map();
      for (const part of (url.searchParams.get("after") || "").split(",").slice(0, 24)) {
        const m = /^([0-9a-f]{32}):(\d{1,16})$/.exec(part);
        if (m && Number.isSafeInteger(Number(m[2]))) after.set(m[1], Number(m[2]));
      }
      const now = Date.now();
      let budget = ctl.budget, truncated = false;
      const size = evs => evs.reduce((n, r) => n + r.blob.length + 40, 0);
      const list = sessionsSummary().filter(s => s.last_ts > now - hours * 3600000).slice(0, 24).map(s => {
        const all = rows.filter(r => r.sid === s.sid);
        let events, reset;
        if (after.has(s.sid)) {
          const fresh = all.filter(r => r.id > after.get(s.sid));
          reset = fresh.length > per; events = fresh.slice(-per);
        } else { reset = true; events = all.slice(-per); }
        if (size(events) > budget) {
          truncated = true;
          let k = 0;
          while (k < events.length && size(events.slice(events.length - k - 1)) <= budget) k++;
          if (k === 0) return { ...s, reset: false, skipped: true, events: [] };
          events = events.slice(-k); reset = true;
        }
        budget -= size(events);
        return { ...s, reset, skipped: false, events: events.map(pub) };
      });
      overviewLog.push({ url: req.url, sessions: list.map(s => ({ sid: s.sid, reset: s.reset, skipped: s.skipped, n_events: s.events.length })) });
      return send(res, 200, withUsage({ now, retention_days: ctl.retention, truncated, sessions: list }));
    }
    if (url.pathname === "/api/events") {
      const sid = url.searchParams.get("sid") || "";
      if (!SID_RE.test(sid)) return send(res, 400, { error: "bad sid" });
      const after = clamp(url.searchParams.get("after_id"), 0, 0, Number.MAX_SAFE_INTEGER);
      const from = clamp(url.searchParams.get("from"), 0, 0, Number.MAX_SAFE_INTEGER);
      const to = clamp(url.searchParams.get("to"), Number.MAX_SAFE_INTEGER, 0, Number.MAX_SAFE_INTEGER);
      const limit = clamp(url.searchParams.get("limit"), 500, 1, 2000);
      const hit = rows.filter(r => r.sid === sid && r.id > after && r.ts >= from && r.ts <= to);
      const page = hit.slice(0, limit);
      return send(res, 200, { events: page.map(pub), next_after_id: page.length ? page[page.length - 1].id : after, more: hit.length > limit });
    }
    return send(res, 404, { error: "not found" });
  });

  return new Promise(resolve => server.listen(port, host, () => {
    const addr = server.address();
    resolve({
      url: `http://${host}:${addr.port}`, close: () => new Promise(r => { server.closeAllConnections?.(); server.close(r); }), rows, overviewLog,
      setRetention: d => { ctl.retention = d; }, setMaxPer: n => { ctl.maxPer = n; }, setBudget: b => { ctl.budget = b; }, setUsage: u => { ctl.usage = u; },
    });
  }));
}

if (process.argv[1] && fileURLToPath(import.meta.url) === path.resolve(process.argv[1])) {
  const ingestToken = process.env.INGEST_TOKEN, viewToken = process.env.VIEW_TOKEN;
  if (!ingestToken || !viewToken) { console.error("請設定 INGEST_TOKEN 和 VIEW_TOKEN"); process.exit(2); }
  startStub({ port: Number(process.env.PORT || 8788), ingestToken, viewToken }).then(s => console.log(`stub listening on ${s.url}`));
}

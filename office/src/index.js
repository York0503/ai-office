// AI 辦公室監控後台（Cloudflare Worker + Durable Object + SQLite）
//
// hooks 端只送「端對端加密的密文」。Worker 看不到內容，只存 ts（毫秒）、sid（32 位小寫 hex）、blob（base64url 密文）。
//
// POST /ingest        hooks 送事件（Authorization: Bearer <INGEST_TOKEN>）
//                     body {"events":[{"ts":<int ms>,"sid":"<32 hex>","blob":"<b64url>"}]}，最多 100 筆，blob ≤ 32800 字元；
//                     任何一筆不合格整包 400、一筆都不存（舊版明文 hook、舊的 0x01 對稱金鑰格式都會被拒）：
//                       格式不合 → 400 {"error":"invalid event","index":i}
//                       |ts − 伺服器現在| > 10 分鐘 → 400 {"error":"ts out of range","index":i}
//                     超過每日上限（DAILY_MAX_EVENTS / DAILY_MAX_BYTES，伺服器 UTC 日）→ 429 {"error":"daily limit"}，整包不存。
//                     DO 寫入丟例外（例如免費方案當日寫入列數或 5 GB 儲存用完）→ 503 {"error":"storage write failed"}，整包不存
//                     （transaction 全部 rollback；不回 500、不帶堆疊）。
//                     成功 → {"ok":true,"n":<筆數>}；空陣列 → {"ok":true,"n":0}（不計入每日用量）。
// GET  /              監控畫面（需要 VIEW_TOKEN：第一次用 /?k=<VIEW_TOKEN> 打開，之後記在 cookie）
// GET  /api/sessions  ?since=<ms>&limit=<1..200>
//                     → {"sessions":[{sid,first_ts,last_ts,n}], "retention_days":<0=永久>, "usage":<用量，見下>}
// GET  /api/overview  ?hours=<1..336>&per=<1..300>&after=<sid>:<id>,<sid>:<id>,...（after 只看前 24 組，不合格的組忽略）
//                     → {"now", "retention_days", "truncated":bool, "usage":<用量，見下>,
//                        "sessions":[{sid,first_ts,last_ts,n,"reset":bool,"skipped":bool,"events":[{id,ts,blob}]}]}
//                     usage = {"day":"YYYY-MM-DD"（伺服器 UTC 日）, "events":<今天已收筆數>, "bytes":<今天已收 blob 字元數>,
//                              "max_events":<DAILY_MAX_EVENTS 解析後>, "max_bytes":<DAILY_MAX_BYTES 解析後>,
//                              "last_limited_ts":<今天最近一次回 429 的 ms，沒有 = null>,
//                              "last_write_error_ts":<最近一次 DO 寫入失敗的 ms，沒有 = null>}
//                     讀用量失敗（例如免費方案當日讀取列數用完）時 usage = null，其他欄位照常。
//                     last_limited_ts / last_write_error_ts 只存在 DO 實例的記憶體（不為了記錄而多寫資料庫列，
//                     免得吃免費方案的寫入額度）；DO 被逐出或重新部署後歸零成 null。
//                     sid 在 after 裡：只回 id > after 的新事件；新事件超過 per 筆時只回最新 per 筆且 reset=true。
//                     sid 不在 after 裡：回最後 per 筆、reset=true。events 一律舊到新。
//                     blob 總字元超過 4,000,000：放不下的對話從最新往回留、reset=true、truncated=true，
//                     之後的對話不查詢、events=[]、skipped=true。
// GET  /api/events    ?sid=&after_id=&from=&to=&limit=  → {events:[{id,ts,blob}], next_after_id, more}
//
// 資料保留：env.RETENTION_DAYS 只接受正整數字串；未設或格式不對 = 永久保留。
import { DurableObject } from "cloudflare:workers";
import DASHBOARD from "./dashboard.html";
import ROSTER from "./roster.json";
import {
  MAX_BLOB_CHARS,
  MAX_SKEW_MS,
  OVERVIEW_MAX_CHARS,
  DAILY_MAX_EVENTS_DEFAULT,
  DAILY_MAX_BYTES_DEFAULT,
  parsePositiveIntVar,
  parseRetentionDays,
  parseAfter,
  utcDay,
} from "./limits.js";

const MAX_BATCH = 100;
const DAILY_KEEP_DAYS = 7; // daily_usage 只留最近 7 天的列
const MIN_BLOB_BYTES = 61; // 1（版本 0x02）+ 32（臨時 X25519 公鑰）+ 12（nonce）+ 16（tag）
const BLOB_VERSION = 0x02; // e2e v2（兩把鑰匙）；0x01（舊的對稱金鑰格式）一律 400，不相容
const RETENTION_EVERY_MS = 10 * 60 * 1000;
const SID_RE = /^[0-9a-f]{32}$/;
const B64URL_RE = /^[A-Za-z0-9_-]+$/;

const JSON_HEADERS = {
  "content-type": "application/json; charset=utf-8",
  "cache-control": "no-store",
  "x-content-type-options": "nosniff",
};

const json = (obj, status = 200) => new Response(JSON.stringify(obj), { status, headers: JSON_HEADERS });

const HTML_SECURITY_HEADERS = {
  "content-type": "text/html; charset=utf-8",
  "cache-control": "no-store",
  "referrer-policy": "no-referrer",
  "x-content-type-options": "nosniff",
};

const LOGIN_CSP = "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'";
const dashboardCsp = (nonce) =>
  `default-src 'none'; script-src 'nonce-${nonce}'; style-src 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; base-uri 'none'; form-action 'self'; frame-ancestors 'none'`;

function same(a, b) {
  if (typeof a !== "string" || typeof b !== "string") return false;
  const ea = new TextEncoder().encode(a);
  const eb = new TextEncoder().encode(b);
  if (ea.length !== eb.length) return false;
  return crypto.subtle.timingSafeEqual(ea, eb);
}

function cookieToken(req) {
  const m = (req.headers.get("cookie") || "").match(/(?:^|;\s*)office_k=([^;]+)/);
  if (!m) return "";
  try { return decodeURIComponent(m[1]); } catch { return ""; }
}

function office(env) {
  return env.OFFICE.get(env.OFFICE.idFromName("office"));
}

function dailyLimits(env) {
  return {
    maxEvents: parsePositiveIntVar(env.DAILY_MAX_EVENTS, DAILY_MAX_EVENTS_DEFAULT),
    maxBytes: parsePositiveIntVar(env.DAILY_MAX_BYTES, DAILY_MAX_BYTES_DEFAULT),
  };
}

const STORAGE_FAILED = () => json({ error: "storage write failed" }, 503);

// 數值參數：沒給 / 非數字 → 預設；超出範圍 → 夾到範圍內。絕不回 NaN。
function intParam(v, def, min, max) {
  if (v === null || v === undefined || v === "") return def;
  const n = Number(v);
  if (!Number.isFinite(n)) return def;
  return Math.min(Math.max(Math.trunc(n), min), max);
}

// 選填的時間參數：沒給或非數字 → null（不篩選）。
function optTsParam(v) {
  if (v === null || v === undefined || v === "") return null;
  const n = Number(v);
  if (!Number.isFinite(n)) return null;
  return Math.min(Math.max(Math.trunc(n), 0), Number.MAX_SAFE_INTEGER);
}

// blob 合格回 true：base64url 字元、長度 ≤ MAX_BLOB_CHARS（32800 字元 = 解碼後 24600 bytes，與 hook 端 E2E_MAX_BLOB 一致）、解碼後 ≥ 61 bytes 且第一個 byte 為 0x02。
// Worker 沒有任何鑰匙，只檢查外型；內容是否真的解得開只有持有私鑰的瀏覽器知道。
function checkBlob(blob) {
  if (typeof blob !== "string" || blob.length === 0 || blob.length > MAX_BLOB_CHARS || !B64URL_RE.test(blob)) return false;
  if (blob.length % 4 === 1) return false; // 不可能是合法的 base64
  let bin;
  try {
    const b64 = blob.replace(/-/g, "+").replace(/_/g, "/");
    bin = atob(b64 + "=".repeat((4 - (b64.length % 4)) % 4));
  } catch {
    return false;
  }
  return bin.length >= MIN_BLOB_BYTES && bin.charCodeAt(0) === BLOB_VERSION;
}

function validEvent(e) {
  if (!e || typeof e !== "object" || Array.isArray(e)) return false;
  const keys = Object.keys(e);
  if (keys.length !== 3) return false;
  if (!Object.hasOwn(e, "ts") || !Object.hasOwn(e, "sid") || !Object.hasOwn(e, "blob")) return false;
  if (!Number.isSafeInteger(e.ts) || e.ts <= 0) return false;
  if (typeof e.sid !== "string" || !SID_RE.test(e.sid)) return false;
  return checkBlob(e.blob);
}

function randomNonce() {
  const b = crypto.getRandomValues(new Uint8Array(16));
  let s = "";
  for (const x of b) s += String.fromCharCode(x);
  return btoa(s);
}

// roster 注入 <script> 內：把 < 和 U+2028/2029 轉義，避免 </script>、<!-- 跳出 script。
function rosterScript() {
  const s = JSON.stringify(ROSTER)
    .replace(/</g, "\\u003c")
    .replace(/\u2028/g, "\\u2028")
    .replace(/\u2029/g, "\\u2029");
  return `window.OFFICE_ROSTER=${s};`;
}

const LOGIN = `<!DOCTYPE html><html lang="zh-Hant" translate="no"><head><meta charset="utf-8">
<meta name="google" content="notranslate">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>AI 辦公室</title>
<style>body{margin:0;min-height:100vh;display:grid;place-items:center;background:#17212a;color:#e9efe6;font-family:system-ui,"PingFang TC","Microsoft JhengHei",sans-serif}
form{display:grid;gap:12px;padding:24px;background:#1f2c37;border:1px solid #34495a;border-radius:10px;width:min(320px,90vw)}
input,button{font:inherit;padding:10px 12px;border-radius:6px;border:1px solid #34495a;background:#17212a;color:inherit}
button{background:#ffb347;color:#17212a;font-weight:700;border:0;cursor:pointer}</style></head>
<body><form method="get" action="/"><b>AI 辦公室 · AI Office</b><label for="k">觀看密碼 / Password</label>
<input id="k" name="k" type="password" autocomplete="current-password" required><button>進入 / Enter</button></form></body></html>`;

export default {
  async fetch(req, env) {
    const url = new URL(req.url);
    if (url.pathname === "/favicon.ico") return new Response(null, { status: 204 });

    if (url.pathname === "/ingest") {
      if (req.method !== "POST") return json({ error: "use POST" }, 405);
      const auth = req.headers.get("authorization") || "";
      if (!env.INGEST_TOKEN || !same(auth, `Bearer ${env.INGEST_TOKEN}`)) return json({ error: "unauthorized" }, 401);
      let body;
      try { body = await req.json(); } catch { return json({ error: "bad json" }, 400); }
      if (!body || typeof body !== "object" || Array.isArray(body) || !Array.isArray(body.events)) {
        return json({ error: "body must be {events:[...]}" }, 400);
      }
      const events = body.events;
      if (events.length > MAX_BATCH) return json({ error: `at most ${MAX_BATCH} events` }, 400);
      const now = Date.now(); // 整個請求只取一次
      for (let i = 0; i < events.length; i++) {
        if (!validEvent(events[i])) return json({ error: "invalid event", index: i }, 400);
        if (Math.abs(events[i].ts - now) > MAX_SKEW_MS) return json({ error: "ts out of range", index: i }, 400);
      }
      if (events.length === 0) return json({ ok: true, n: 0 });
      const clean = events.map((e) => ({ ts: e.ts, sid: e.sid, blob: e.blob }));
      let r;
      try {
        r = await office(env).ingest(clean, { now, retentionDays: parseRetentionDays(env.RETENTION_DAYS), ...dailyLimits(env) });
      } catch (e) {
        // DO 呼叫本身失敗（例外沒被 DO 內部接住、DO 重啟中等）：一樣回 503，不讓例外變成 500 帶堆疊。
        // 這種情況 DO 可能來不及記 last_write_error_ts。
        console.error("ingest: DO call failed:", String(e && e.message).slice(0, 200));
        return STORAGE_FAILED();
      }
      if (r.limited) return json({ error: "daily limit" }, 429);
      if (r.writeError) return STORAGE_FAILED();
      return json({ ok: true, n: r.n });
    }

    // 以下都要觀看密碼
    const k = url.searchParams.get("k");
    const authed = !!env.VIEW_TOKEN && (same(k || "", env.VIEW_TOKEN) || same(cookieToken(req), env.VIEW_TOKEN));

    if (url.pathname === "/") {
      if (!authed) {
        return new Response(LOGIN, { status: 401, headers: { ...HTML_SECURITY_HEADERS, "content-security-policy": LOGIN_CSP } });
      }
      if (k) {
        return new Response(null, {
          status: 302,
          headers: {
            location: "/",
            "set-cookie": `office_k=${encodeURIComponent(k)}; Path=/; Max-Age=31536000; HttpOnly; Secure; SameSite=Lax`,
            "cache-control": "no-store",
            "referrer-policy": "no-referrer",
          },
        });
      }
      const nonce = randomNonce();
      const roster = rosterScript();
      // 用函式形式替換，避免 roster 裡的 $&、$' 等被當成特殊樣式；nonce 用 split/join 換掉「所有」出現處。
      const page = DASHBOARD.replace("/*__OFFICE_CONFIG__*/", () => roster).split("__CSP_NONCE__").join(nonce);
      return new Response(page, {
        headers: { ...HTML_SECURITY_HEADERS, "content-security-policy": dashboardCsp(nonce) },
      });
    }

    if (!authed) return json({ error: "unauthorized" }, 401);
    const q = url.searchParams;

    if (url.pathname === "/api/sessions") {
      const since = intParam(q.get("since"), 0, 0, Number.MAX_SAFE_INTEGER);
      const limit = intParam(q.get("limit"), 50, 1, 200);
      const r = await office(env).sessions(since, limit, dailyLimits(env));
      return json({ sessions: r.sessions, retention_days: parseRetentionDays(env.RETENTION_DAYS), usage: r.usage });
    }
    if (url.pathname === "/api/overview") {
      const hours = intParam(q.get("hours"), 24, 1, 336);
      const per = intParam(q.get("per"), 300, 1, 300);
      const after = [...parseAfter(q.get("after"))]; // [[sid, id], ...]，DO 端再轉回 Map
      const ov = await office(env).overview(hours, per, after, dailyLimits(env));
      return json({
        now: ov.now, retention_days: parseRetentionDays(env.RETENTION_DAYS), truncated: ov.truncated, usage: ov.usage, sessions: ov.sessions,
      });
    }
    if (url.pathname === "/api/events") {
      const sid = q.get("sid") || "";
      if (!SID_RE.test(sid)) return json({ error: "sid must be 32 lowercase hex" }, 400);
      const afterId = intParam(q.get("after_id"), 0, 0, Number.MAX_SAFE_INTEGER);
      const from = optTsParam(q.get("from"));
      const to = optTsParam(q.get("to"));
      const limit = intParam(q.get("limit"), 500, 1, 2000);
      return json(await office(env).events(sid, afterId, from, to, limit));
    }
    return json({ error: "not found" }, 404);
  },
};

export class Office extends DurableObject {
  constructor(ctx, env) {
    super(ctx, env);
    this.ctx = ctx;
    this.sql = ctx.storage.sql;
    this.lastRetention = 0; // 這個實例上次跑保留清理的時間（只在記憶體）
    // 以下兩個只在記憶體：DO 被逐出 / 重新部署就歸零（null）。刻意不寫進資料庫——
    // 每次 429 都寫一列會吃掉免費方案的每日寫入列數，而且寫入失敗時本來就寫不進去。
    this.lastLimitedTs = null; // 最近一次回 429（每日上限）的時間（ms）
    this.lastWriteErrorTs = null; // 最近一次寫入 transaction 丟例外的時間（ms）
    // 舊版明文表直接丟掉（不可還原，刻意的：舊資料是明文）。
    this.sql.exec("DROP TABLE IF EXISTS events");
    this.sql.exec("DROP TABLE IF EXISTS sessions");
    this.sql.exec(`CREATE TABLE IF NOT EXISTS events_v2 (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      ts INTEGER NOT NULL,
      sid TEXT NOT NULL,
      blob TEXT NOT NULL)`);
    this.sql.exec("CREATE INDEX IF NOT EXISTS idx_events_v2_sid_id ON events_v2(sid, id)");
    this.sql.exec("CREATE INDEX IF NOT EXISTS idx_events_v2_ts ON events_v2(ts)");
    this.sql.exec(`CREATE TABLE IF NOT EXISTS sessions_v2 (
      sid TEXT PRIMARY KEY,
      first_ts INTEGER,
      last_ts INTEGER,
      n INTEGER)`);
    // /api/overview、/api/sessions 每次輪詢都用 last_ts 篩選排序；沒有這個索引會每次掃過整張 sessions_v2，
    // 對話一多（永久保留時只增不減）就會吃光免費方案每天 500 萬列的讀取額度。代價是每筆事件多寫約 1 列。
    this.sql.exec("CREATE INDEX IF NOT EXISTS idx_sessions_v2_last_ts ON sessions_v2(last_ts)");
    this.sql.exec(`CREATE TABLE IF NOT EXISTS daily_usage (
      day TEXT PRIMARY KEY,
      events INTEGER NOT NULL,
      bytes INTEGER NOT NULL)`);
  }

  // 寫入用的 exec：回傳這句寫了幾列（SqlStorageCursor.rowsWritten，含索引、sqlite_sequence；免費方案的計費單位）。
  write(query, ...args) {
    const c = this.sql.exec(query, ...args);
    c.toArray(); // 確保整句跑完再讀 rowsWritten
    return c.rowsWritten;
  }

  // events 已在 Worker 端驗證過。整包在一個 transaction 裡：全有或全無。
  // opts = {now, retentionDays, maxEvents, maxBytes}（Worker 端已解析好）。
  // 回傳 {n, rows_written, retention_rows_written}、{limited:true}（超過今天的每日上限，一筆都不存）
  // 或 {writeError:true}（transaction 丟例外、已整包 rollback）。
  // rows_written / retention_rows_written 只給測試量測每筆事件吃掉多少免費方案寫入列數，Worker 不會回給外面。
  ingest(events, opts) {
    const now = opts.now;
    const today = utcDay(now);
    const batchBytes = events.reduce((sum, e) => sum + e.blob.length, 0);
    let result;
    try {
      result = this.ctx.storage.transactionSync(() => {
        let rows = this.write("DELETE FROM daily_usage WHERE day < ?", utcDay(now - DAILY_KEEP_DAYS * 86400000));
        const row = this.sql.exec("SELECT events, bytes FROM daily_usage WHERE day = ?", today).toArray()[0];
        const usedEvents = row ? row.events : 0;
        const usedBytes = row ? row.bytes : 0;
        if (usedEvents + events.length > opts.maxEvents || usedBytes + batchBytes > opts.maxBytes) {
          return { limited: true };
        }
        for (const e of events) {
          rows += this.write("INSERT INTO events_v2 (ts, sid, blob) VALUES (?, ?, ?)", e.ts, e.sid, e.blob);
          rows += this.write(`INSERT INTO sessions_v2 (sid, first_ts, last_ts, n) VALUES (?, ?, ?, 1)
            ON CONFLICT(sid) DO UPDATE SET
              first_ts = MIN(sessions_v2.first_ts, excluded.first_ts),
              last_ts = MAX(sessions_v2.last_ts, excluded.last_ts),
              n = sessions_v2.n + 1`, e.sid, e.ts, e.ts);
        }
        rows += this.write(`INSERT INTO daily_usage (day, events, bytes) VALUES (?, ?, ?)
          ON CONFLICT(day) DO UPDATE SET
            events = daily_usage.events + excluded.events,
            bytes = daily_usage.bytes + excluded.bytes`, today, events.length, batchBytes);
        return { n: events.length, rows_written: rows, retention_rows_written: 0 };
      });
    } catch (e) {
      this.lastWriteErrorTs = Date.now();
      console.error("ingest: storage write failed:", String(e && e.message).slice(0, 200));
      return { writeError: true };
    }
    if (result.limited) {
      this.lastLimitedTs = now;
      return result;
    }
    const t = Date.now();
    if (this.lastRetention === 0 || t - this.lastRetention >= RETENTION_EVERY_MS) {
      this.lastRetention = t;
      // 事件已經 commit：清理失敗不能讓這次 ingest 回錯（hook 會重送、造成重複），只記下寫入失敗時間。
      try {
        result.retention_rows_written = this.applyRetention(opts.retentionDays, t);
      } catch (e) {
        this.lastWriteErrorTs = Date.now();
        console.error("retention: storage write failed:", String(e && e.message).slice(0, 200));
      }
    }
    return result;
  }

  // 回傳這次清理寫了幾列（刪除也算寫入）。
  applyRetention(days, now) {
    if (!(days > 0)) return 0; // 永久保留
    const cutoff = now - days * 86400000;
    return this.ctx.storage.transactionSync(() => {
      let rows = this.write("DELETE FROM events_v2 WHERE ts < ?", cutoff);
      // 只有 first_ts < cutoff 的對話可能少了事件，只重算這些。
      rows += this.write(`DELETE FROM sessions_v2 WHERE first_ts < ?
        AND NOT EXISTS (SELECT 1 FROM events_v2 e WHERE e.sid = sessions_v2.sid)`, cutoff);
      rows += this.write(`UPDATE sessions_v2 SET
          first_ts = (SELECT MIN(ts) FROM events_v2 e WHERE e.sid = sessions_v2.sid),
          last_ts  = (SELECT MAX(ts) FROM events_v2 e WHERE e.sid = sessions_v2.sid),
          n        = (SELECT COUNT(*) FROM events_v2 e WHERE e.sid = sessions_v2.sid)
        WHERE first_ts < ?`, cutoff);
      return rows;
    });
  }

  // 今天的用量（格式見檔頭）。limits = {maxEvents, maxBytes}（Worker 端已解析好）；now 只給測試指定，預設 Date.now()。
  // 讀取失敗回 null，不讓整個 API 壞掉。
  usage(limits, now = Date.now()) {
    const day = utcDay(now);
    let row;
    try {
      row = this.sql.exec("SELECT events, bytes FROM daily_usage WHERE day = ?", day).toArray()[0];
    } catch (e) {
      console.error("usage: read failed:", String(e && e.message).slice(0, 200));
      return null;
    }
    return {
      day,
      events: row ? row.events : 0,
      bytes: row ? row.bytes : 0,
      max_events: limits.maxEvents,
      max_bytes: limits.maxBytes,
      // 429 是「今天」的事：跨 UTC 日就不算了
      last_limited_ts: this.lastLimitedTs !== null && utcDay(this.lastLimitedTs) === day ? this.lastLimitedTs : null,
      last_write_error_ts: this.lastWriteErrorTs,
    };
  }

  // 用量跟著同一次 DO 呼叫一起回，不多花一次 DO 請求（免費方案每天 10 萬次）。
  sessions(since, limit, limits) {
    const sessions = this.sql
      .exec("SELECT sid, first_ts, last_ts, n FROM sessions_v2 WHERE last_ts >= ? ORDER BY last_ts DESC LIMIT ?", since, limit)
      .toArray();
    return { sessions, usage: this.usage(limits) };
  }

  // 最近 hours 小時有動的對話（最多 24 個，last_ts 新到舊），每個附事件（舊到新）。
  // after = [[sid, id], ...]（Worker 端已驗證格式）：有給的 sid 只回 id > after 的新事件（增量），沒給的回最後 per 筆。
  // reset=true 表示「這次回的不是接在 after 後面的完整增量」，畫面要整個換掉該對話。
  // blob 總字元以 OVERVIEW_MAX_CHARS 為上限，超過時截斷（見檔頭註解）。
  overview(hours, per, after, limits) {
    const now = Date.now();
    const cutoff = now - hours * 3600000;
    const afterMap = new Map(Array.isArray(after) ? after : []);
    const rows = this.sql
      .exec("SELECT sid, first_ts, last_ts, n FROM sessions_v2 WHERE last_ts >= ? ORDER BY last_ts DESC LIMIT 24", cutoff)
      .toArray();
    let budget = OVERVIEW_MAX_CHARS;
    let truncated = false;
    const sessions = [];
    for (const s of rows) {
      const out = { sid: s.sid, first_ts: s.first_ts, last_ts: s.last_ts, n: s.n, reset: false, skipped: false, events: [] };
      sessions.push(out);
      if (truncated) { out.skipped = true; continue; } // 前面已經放不下：不再查詢
      let evs; // 新到舊
      if (afterMap.has(s.sid)) {
        evs = this.sql
          .exec("SELECT id, ts, blob FROM events_v2 WHERE sid = ? AND id > ? ORDER BY id DESC LIMIT ?", s.sid, afterMap.get(s.sid), per + 1)
          .toArray();
        if (evs.length > per) { evs.length = per; out.reset = true; }
      } else {
        evs = this.sql
          .exec("SELECT id, ts, blob FROM events_v2 WHERE sid = ? ORDER BY id DESC LIMIT ?", s.sid, per)
          .toArray();
        out.reset = true;
      }
      // 從最新往回放，放到預算用完為止
      let used = 0;
      let keep = 0;
      while (keep < evs.length && used + evs[keep].blob.length <= budget) { used += evs[keep].blob.length; keep++; }
      if (keep < evs.length) {
        truncated = true;
        if (keep === 0) { out.skipped = true; out.reset = false; continue; } // 連一筆都放不下：當成 skipped
        evs.length = keep;
        out.reset = true;
      }
      budget -= used;
      out.events = evs.reverse();
    }
    return { now, truncated, usage: this.usage(limits, now), sessions };
  }

  events(sid, afterId, from, to, limit) {
    let q = "SELECT id, ts, blob FROM events_v2 WHERE sid = ? AND id > ?";
    const args = [sid, afterId];
    if (from !== null) { q += " AND ts >= ?"; args.push(from); }
    if (to !== null) { q += " AND ts <= ?"; args.push(to); }
    q += " ORDER BY id LIMIT ?";
    args.push(limit + 1);
    const rows = this.sql.exec(q, ...args).toArray();
    const more = rows.length > limit;
    if (more) rows.length = limit;
    return { events: rows, next_after_id: rows.length ? rows[rows.length - 1].id : afterId, more };
  }
}

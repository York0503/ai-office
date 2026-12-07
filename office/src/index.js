// AI 辦公室監控後台（Cloudflare Worker + Durable Object）
// POST /ingest        hooks 送事件進來（需要 Authorization: Bearer <INGEST_TOKEN>）
// GET  /              監控畫面（需要 VIEW_TOKEN：第一次用 /?k=<VIEW_TOKEN> 打開，之後記在 cookie）
// GET  /api/sessions  最近的對話列表
// GET  /api/events    某個對話的事件（?session=&since=）
// GET  /api/overview  總覽：最近有動的每個對話，各附最近的精簡事件（畫面自己算出誰在做什麼）
import { DurableObject } from "cloudflare:workers";
import DASHBOARD from "./dashboard.html";
import ROSTER from "./roster.json";

const MAX_BATCH = 100;
const KEEP_ROWS = 50000;
const KEEP_DAYS = 14;

const json = (obj, status = 200) =>
  new Response(JSON.stringify(obj), {
    status,
    headers: { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" },
  });

function same(a, b) {
  if (typeof a !== "string" || typeof b !== "string") return false;
  const ea = new TextEncoder().encode(a);
  const eb = new TextEncoder().encode(b);
  if (ea.length !== eb.length) return false;
  return crypto.subtle.timingSafeEqual(ea, eb);
}

function cookieToken(req) {
  const m = (req.headers.get("cookie") || "").match(/(?:^|;\s*)office_k=([^;]+)/);
  return m ? decodeURIComponent(m[1]) : "";
}

function office(env) {
  return env.OFFICE.get(env.OFFICE.idFromName("office"));
}

const LOGIN = `<!DOCTYPE html><html lang="zh-Hant"><head><meta charset="utf-8">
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
      const events = Array.isArray(body?.events) ? body.events : [body];
      const n = await office(env).ingest(events.slice(0, MAX_BATCH));
      return json({ ok: true, n });
    }

    // 以下都要觀看密碼
    const k = url.searchParams.get("k");
    const authed = env.VIEW_TOKEN && (same(k || "", env.VIEW_TOKEN) || same(cookieToken(req), env.VIEW_TOKEN));

    if (url.pathname === "/") {
      if (!authed) return new Response(LOGIN, { status: 401, headers: { "content-type": "text/html; charset=utf-8" } });
      if (k) {
        return new Response(null, {
          status: 302,
          headers: {
            location: "/",
            "set-cookie": `office_k=${encodeURIComponent(k)}; Path=/; Max-Age=31536000; HttpOnly; Secure; SameSite=Lax`,
          },
        });
      }
      const page = DASHBOARD.replace("/*__OFFICE_CONFIG__*/", `window.OFFICE_ROSTER=${JSON.stringify(ROSTER)};`);
      return new Response(page, { headers: { "content-type": "text/html; charset=utf-8", "cache-control": "no-store" } });
    }

    if (!authed) return json({ error: "unauthorized" }, 401);
    if (url.pathname === "/api/sessions") return json(await office(env).sessions());
    if (url.pathname === "/api/overview") {
      const hours = Math.min(Math.max(Number(url.searchParams.get("hours") || 24) || 24, 1), 336);
      return json(await office(env).overview(hours));
    }
    if (url.pathname === "/api/events") {
      const session = url.searchParams.get("session") || "";
      const since = Number(url.searchParams.get("since") || 0) || 0;
      const limit = Math.min(Number(url.searchParams.get("limit") || 500) || 500, 2000);
      return json(await office(env).events(session, since, limit));
    }
    return json({ error: "not found" }, 404);
  },
};

export class Office extends DurableObject {
  constructor(ctx, env) {
    super(ctx, env);
    this.sql = ctx.storage.sql;
    this.sql.exec(`CREATE TABLE IF NOT EXISTS events (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      ts INTEGER NOT NULL,
      session TEXT NOT NULL,
      event TEXT,
      agent_id TEXT,
      body TEXT NOT NULL)`);
    this.sql.exec(`CREATE INDEX IF NOT EXISTS idx_events_session ON events(session, id)`);
    this.sql.exec(`CREATE TABLE IF NOT EXISTS sessions (
      session TEXT PRIMARY KEY,
      first_ts INTEGER, last_ts INTEGER, n INTEGER DEFAULT 0,
      title TEXT, ended INTEGER DEFAULT 0)`);
  }

  ingest(events) {
    let n = 0;
    for (const e of events) {
      if (!e || typeof e !== "object") continue;
      if (!e.hook_event_name) continue; // 手動測試送的空物件 {} 之類，不要在畫面上變成一個「unknown」對話
      const session = String(e.session_id || "unknown").slice(0, 120);
      const ts = Number(e.ts) || Date.now();
      const ev = String(e.hook_event_name || "").slice(0, 40);
      const body = JSON.stringify(e).slice(0, 32000);
      this.sql.exec("INSERT INTO events (ts, session, event, agent_id, body) VALUES (?, ?, ?, ?, ?)",
        ts, session, ev, e.agent_id ? String(e.agent_id).slice(0, 120) : null, body);
      const promptText = String(e.prompt || "").trimStart();
      const isSystem = promptText.startsWith("<") || promptText.slice(0, 200).includes("[Subagent hand-back]");
      const title = ev === "UserPromptSubmit" && !e.agent_id && promptText && !isSystem ? promptText.slice(0, 80) : null;
      this.sql.exec(`INSERT INTO sessions (session, first_ts, last_ts, n, title, ended) VALUES (?, ?, ?, 1, ?, ?)
        ON CONFLICT(session) DO UPDATE SET
          last_ts = MAX(sessions.last_ts, excluded.last_ts),
          n = sessions.n + 1,
          title = COALESCE(sessions.title, excluded.title),
          ended = CASE WHEN excluded.ended = 1 THEN 1 WHEN ? = 'UserPromptSubmit' THEN 0 ELSE sessions.ended END`,
        session, ts, ts, title, ev === "SessionEnd" ? 1 : 0, isSystem ? "" : ev);
      n++;
    }
    if (Math.random() < 0.02) this.cleanup();
    return n;
  }

  cleanup() {
    this.sql.exec("DELETE FROM events WHERE id < (SELECT MAX(id) FROM events) - ?", KEEP_ROWS);
    const cutoff = Date.now() - KEEP_DAYS * 86400000;
    this.sql.exec("DELETE FROM events WHERE ts < ?", cutoff);
    this.sql.exec("DELETE FROM sessions WHERE last_ts < ?", cutoff);
  }

  sessions() {
    return this.sql.exec("SELECT session, first_ts, last_ts, n, title, ended FROM sessions ORDER BY last_ts DESC LIMIT 40").toArray();
  }

  // 總覽用：最近 N 小時有動的對話（最多 24 個），每個附最近 300 筆精簡事件。
  // 只取畫面需要的欄位，不送完整內容，省流量；思考和診斷事件不算在內。
  overview(hours) {
    const cutoff = Date.now() - hours * 3600000;
    const list = this.sql
      .exec("SELECT session, first_ts, last_ts, n, title, ended FROM sessions WHERE last_ts > ? ORDER BY last_ts DESC LIMIT 24", cutoff)
      .toArray();
    for (const s of list) {
      s.events = this.sql
        .exec(`SELECT id, ts, event AS hook_event_name, agent_id,
            json_extract(body, '$.agent_type') AS agent_type,
            json_extract(body, '$.tool_name') AS tool_name,
            json_extract(body, '$.tool_input.subagent_type') AS subagent_type,
            substr(json_extract(body, '$.tool_input.description'), 1, 160) AS description,
            substr(COALESCE(json_extract(body, '$.tool_input.command'), json_extract(body, '$.tool_input.file_path'),
              json_extract(body, '$.tool_input.notebook_path'), json_extract(body, '$.tool_input.query'),
              json_extract(body, '$.tool_input.url'), json_extract(body, '$.tool_input.pattern'),
              json_extract(body, '$.tool_input.skill')), 1, 200) AS arg,
            substr(json_extract(body, '$.prompt'), 1, 400) AS prompt,
            substr(json_extract(body, '$.message'), 1, 200) AS message,
            json_extract(body, '$.cwd') AS cwd,
            json_extract(body, '$.client') AS client,
            json_extract(body, '$.remote') AS remote,
            json_extract(body, '$.source') AS source
          FROM events WHERE session = ? AND event NOT IN ('Thinking', 'Diag') ORDER BY id DESC LIMIT 300`, s.session)
        .toArray()
        .reverse();
    }
    return list;
  }

  events(session, since, limit) {
    return this.sql
      .exec("SELECT id, body FROM events WHERE session = ? AND id > ? ORDER BY id LIMIT ?", session, since, limit)
      .toArray()
      .map((r) => {
        try { return { id: r.id, ...JSON.parse(r.body) }; } catch { return { id: r.id }; }
      });
  }
}

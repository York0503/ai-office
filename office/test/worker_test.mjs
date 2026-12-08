#!/usr/bin/env node
// 監控後台 Worker 的本機整合測試。會自己啟停 `wrangler dev --local`，不碰任何正式網址或資料。
//
//   node office/test/worker_test.mjs            跑完整測試（每次用乾淨的暫存資料夾）
//   node office/test/worker_test.mjs --serve    只啟動本機 Worker，不測；Ctrl+C 結束
//
// 環境變數（都選填）：
//   OFFICE_TEST_PORT          port，預設 8787
//   OFFICE_TEST_INGEST_TOKEN  本機測試用 INGEST_TOKEN，未指定則隨機
//   OFFICE_TEST_VIEW_TOKEN    本機測試用 VIEW_TOKEN，未指定則隨機
//   OFFICE_TEST_PERSIST       （只在 --serve）資料夾路徑，指定則沿用、結束時不刪
//   OFFICE_TEST_RETENTION_DAYS（只在 --serve）傳給 Worker 的 RETENTION_DAYS
//
// 事件 ts 只接受伺服器時間 ±10 分鐘，所以保留測試是停機後直接改 persist 資料夾裡 DO 的 SQLite（node:sqlite，沒有就用 python3）。
//
// token 用 `--var` 傳給 wrangler，不寫 .dev.vars。正式的 OFFICE_INGEST_URL / OFFICE_INGEST_TOKEN 完全不使用，
// 而且會從子程序的環境變數裡拿掉。
import { spawn, spawnSync } from "node:child_process";
import { randomBytes } from "node:crypto";
import { mkdtempSync, rmSync, existsSync, readdirSync } from "node:fs";
import { createRequire } from "node:module";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import {
  MAX_BLOB_CHARS, MAX_SKEW_MS, OVERVIEW_MAX_CHARS, DAILY_MAX_EVENTS_DEFAULT, DAILY_MAX_BYTES_DEFAULT,
  parsePositiveIntVar, parseRetentionDays, parseAfter, utcDay,
} from "../src/limits.js";

const OFFICE_DIR = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const WRANGLER = join(OFFICE_DIR, "node_modules", ".bin", process.platform === "win32" ? "wrangler.cmd" : "wrangler");
const PORT = Number(process.env.OFFICE_TEST_PORT || 8787);
const BASE = `http://127.0.0.1:${PORT}`;
const INGEST = process.env.OFFICE_TEST_INGEST_TOKEN || randomBytes(24).toString("hex");
const VIEW = process.env.OFFICE_TEST_VIEW_TOKEN || randomBytes(24).toString("hex");
const SERVE = process.argv.includes("--serve");

let child = null;
let childLog = "";
const tempDirs = [];

// ---------- 子程序管理 ----------
function childEnv() {
  const env = { ...process.env, WRANGLER_SEND_METRICS: "false", NO_UPDATE_NOTIFIER: "1", FORCE_COLOR: "0" };
  delete env.OFFICE_INGEST_URL;
  delete env.OFFICE_INGEST_TOKEN;
  return env;
}

async function up() {
  try {
    const r = await fetch(`${BASE}/favicon.ico`, { signal: AbortSignal.timeout(1500) });
    return r.status === 204;
  } catch {
    return false;
  }
}

async function portBusy() {
  try {
    await fetch(`${BASE}/`, { signal: AbortSignal.timeout(1500) });
    return true;
  } catch {
    return false;
  }
}

async function startWorker(persistDir, extraVars = {}) {
  if (!existsSync(WRANGLER)) throw new Error(`找不到 ${WRANGLER}，請先在 office/ 跑 npm ci`);
  if (await portBusy()) throw new Error(`port ${PORT} 已經有東西在跑，請先關掉或用 OFFICE_TEST_PORT 換一個`);
  const vars = { INGEST_TOKEN: INGEST, VIEW_TOKEN: VIEW, ...extraVars };
  const args = ["dev", "--local", "--ip", "127.0.0.1", "--port", String(PORT), "--persist-to", persistDir,
    "--show-interactive-dev-session=false"];
  for (const [k, v] of Object.entries(vars)) args.push("--var", `${k}:${v}`);
  childLog = "";
  child = spawn(WRANGLER, args, {
    cwd: OFFICE_DIR,
    env: childEnv(),
    stdio: ["ignore", "pipe", "pipe"],
    detached: process.platform !== "win32", // 自成一個 process group，才能連 workerd 一起殺掉
  });
  const keep = (b) => { childLog = (childLog + b.toString()).slice(-20000); if (SERVE) process.stderr.write(b); };
  child.stdout.on("data", keep);
  child.stderr.on("data", keep);
  let exited = null;
  child.on("exit", (code, sig) => { exited = { code, sig }; });
  const deadline = Date.now() + 90000;
  while (Date.now() < deadline) {
    if (exited) throw new Error(`wrangler dev 提早結束 (${JSON.stringify(exited)})\n${childLog}`);
    if (await up()) return;
    await new Promise((r) => setTimeout(r, 500));
  }
  throw new Error(`wrangler dev 90 秒內沒有就緒\n${childLog}`);
}

async function stopWorker() {
  const c = child;
  child = null;
  if (!c || c.exitCode !== null || c.signalCode !== null) return;
  const done = new Promise((r) => c.once("exit", r));
  killTree(c, "SIGTERM");
  const t = setTimeout(() => killTree(c, "SIGKILL"), 5000);
  await done;
  clearTimeout(t);
  // 等 port 真的放掉（workerd 可能稍晚才結束）
  for (let i = 0; i < 40 && (await portBusy()); i++) await new Promise((r) => setTimeout(r, 250));
}

function killTree(c, sig) {
  try {
    if (process.platform !== "win32") process.kill(-c.pid, sig);
    else c.kill(sig);
  } catch {}
}

function cleanupSync() {
  if (child) killTree(child, "SIGKILL");
  for (const d of tempDirs) { try { rmSync(d, { recursive: true, force: true }); } catch {} }
}
process.on("exit", cleanupSync);
for (const s of ["SIGINT", "SIGTERM", "SIGHUP"]) process.on(s, () => { cleanupSync(); process.exit(130); });

// ---------- 測試小工具 ----------
let pass = 0;
let fail = 0;
const failures = [];
function check(name, cond, detail = "") {
  if (cond) { pass++; console.log(`  ok   ${name}`); }
  else { fail++; failures.push(name); console.log(`  FAIL ${name}${detail ? ` -- ${detail}` : ""}`); }
}
const eq = (a, b) => JSON.stringify(a) === JSON.stringify(b);
const sortedKeys = (o) => Object.keys(o).sort();

const hex32 = () => randomBytes(16).toString("hex");
// 合法密文外型（e2e v2）：0x02 + 32 bytes 臨時公鑰 + 12 bytes nonce + ≥16 bytes（密文 + tag），base64url 無 padding
// extra = 版本、臨時公鑰、nonce 之後的位元組數；總長 = 45 + extra
function blob(extra = 16 + Math.floor(Math.random() * 40), first = 0x02) {
  const b = randomBytes(1 + 32 + 12 + extra);
  b[0] = first;
  return b.toString("base64url");
}
const ev = (sid, ts = Date.now(), b = blob()) => ({ ts, sid, blob: b });

async function ingest(body, token = INGEST) {
  const r = await fetch(`${BASE}/ingest`, {
    method: "POST",
    headers: { "content-type": "application/json", authorization: `Bearer ${token}` },
    body: typeof body === "string" ? body : JSON.stringify(body),
  });
  let data = null;
  try { data = await r.json(); } catch {}
  return { status: r.status, data };
}
async function api(path, { auth = true } = {}) {
  const r = await fetch(`${BASE}${path}`, { headers: auth ? { cookie: `office_k=${encodeURIComponent(VIEW)}` } : {} });
  let data = null;
  try { data = await r.json(); } catch {}
  return { status: r.status, data, headers: r.headers };
}
const allSessions = async () => (await api("/api/sessions?limit=200")).data?.sessions;
const USAGE_KEYS = ["bytes", "day", "events", "last_limited_ts", "last_write_error_ts", "max_bytes", "max_events"];
// usage 欄位的外型；want 裡有的欄位要完全相等
function checkUsageShape(label, u, want = {}) {
  check(`${label} usage key 只有 ${USAGE_KEYS.join(",")}`, !!u && eq(sortedKeys(u), USAGE_KEYS), JSON.stringify(u));
  if (!u) return;
  check(`${label} usage.day 是今天（UTC）`, u.day === utcDay(Date.now()), u.day);
  check(`${label} usage.events / bytes 是非負整數`, Number.isSafeInteger(u.events) && u.events >= 0 && Number.isSafeInteger(u.bytes) && u.bytes >= 0);
  for (const [k, v] of Object.entries(want)) check(`${label} usage.${k} = ${v}`, u[k] === v, JSON.stringify(u[k]));
}
const DAY = 86400000;
const MIN = 60000;

// ---------- 測試 ----------
async function testIngestValidation() {
  console.log("[1] /ingest 驗證");
  const sid = hex32();
  check("錯 token → 401", (await ingest({ events: [ev(sid)] }, "wrong")).status === 401);
  check("沒有 Authorization → 401", (await fetch(`${BASE}/ingest`, { method: "POST", body: "{}" })).status === 401);
  check("GET /ingest → 405", (await fetch(`${BASE}/ingest`)).status === 405);

  const plain = { hook_event_name: "UserPromptSubmit", session_id: "abc", prompt: "這是明文" };
  check("明文單一事件（舊版無 events 包裝）→ 400", (await ingest(plain)).status === 400);
  check("明文事件放在 events 裡 → 400", (await ingest({ events: [plain] })).status === 400);
  check("body 是陣列 → 400", (await ingest([ev(sid)])).status === 400);
  check("body 是 null → 400", (await ingest("null")).status === 400);
  check("body 不是 JSON → 400", (await ingest("not json")).status === 400);
  check("events 不是陣列 → 400", (await ingest({ events: ev(sid) })).status === 400);

  const mixSid = hex32();
  const mixed = await ingest({ events: [ev(mixSid), { ...ev(mixSid), sid: "XYZ" }] });
  check("一筆合法一筆不合法 → 400", mixed.status === 400);

  check("多一個 key → 400", (await ingest({ events: [{ ...ev(sid), extra: 1 }] })).status === 400);
  check("少一個 key → 400", (await ingest({ events: [{ ts: Date.now(), sid }] })).status === 400);
  check("sid 大寫 → 400", (await ingest({ events: [ev(sid.toUpperCase().replace(/^./, "A"))] })).status === 400);
  check("sid 長度不對 → 400", (await ingest({ events: [ev(sid.slice(0, 31))] })).status === 400);
  check("ts = 0 → 400", (await ingest({ events: [ev(sid, 0)] })).status === 400);
  check("ts 負數 → 400", (await ingest({ events: [ev(sid, -5)] })).status === 400);
  check("ts 小數 → 400", (await ingest({ events: [ev(sid, 1.5)] })).status === 400);
  check("ts 字串 → 400", (await ingest({ events: [ev(sid, String(Date.now()))] })).status === 400);
  check("ts 超過安全整數 → 400", (await ingest({ events: [ev(sid, 2 ** 53)] })).status === 400);
  check("blob 首 byte 0x01（舊的對稱金鑰格式）→ 400", (await ingest({ events: [ev(sid, Date.now(), blob(20, 0x01))] })).status === 400);
  check("blob 首 byte 0x01、長度夠長也 → 400", (await ingest({ events: [ev(sid, Date.now(), blob(500, 0x01))] })).status === 400);
  check("blob 首 byte 0x03 → 400", (await ingest({ events: [ev(sid, Date.now(), blob(20, 0x03))] })).status === 400);
  check("blob 首 byte 0x00 → 400", (await ingest({ events: [ev(sid, Date.now(), blob(20, 0x00))] })).status === 400);
  check("blob 太短（解碼 60 bytes）→ 400", (await ingest({ events: [ev(sid, Date.now(), blob(15))] })).status === 400);
  check("舊格式最小長度（29 bytes、首 byte 0x02）→ 400", (await ingest({ events: [ev(sid, Date.now(), randomBytes(29).fill(2, 0, 1).toString("base64url"))] })).status === 400);
  check("blob 剛好 61 bytes、首 byte 0x02 → 200", (await ingest({ events: [ev(hex32(), Date.now(), blob(16))] })).status === 200);
  check("blob 有 padding '=' → 400", (await ingest({ events: [ev(sid, Date.now(), blob(17) + "=")] })).status === 400);
  check("blob 是標準 base64 字元 '+' → 400", (await ingest({ events: [ev(sid, Date.now(), "AQ" + "+".repeat(40))] })).status === 400);
  check("blob 不是字串 → 400", (await ingest({ events: [ev(sid, Date.now(), 123)] })).status === 400);
  const maxBlob = blob(24600 - 45); // 解碼 24600 bytes
  const overBlob = blob(24601 - 45); // 解碼 24601 bytes
  check("（前提）24600 bytes = 32800 字元、24601 bytes > 32800 字元", maxBlob.length === 32800 && overBlob.length > 32800,
    `${maxBlob.length} / ${overBlob.length}`);
  check("blob 解碼 24600 bytes（32800 字元）→ 200", (await ingest({ events: [ev(hex32(), Date.now(), maxBlob)] })).status === 200);
  check("blob 解碼 24601 bytes → 400", (await ingest({ events: [ev(sid, Date.now(), overBlob)] })).status === 400);
  check("blob 空字串 → 400", (await ingest({ events: [ev(sid, Date.now(), "")] })).status === 400);
  const many = Array.from({ length: 101 }, () => ev(sid));
  check("101 筆 → 400", (await ingest({ events: many })).status === 400);
  const empty = await ingest({ events: [] });
  check("空陣列 → 200 {ok:true,n:0}", empty.status === 200 && eq(empty.data, { ok: true, n: 0 }), JSON.stringify(empty.data));

  const list = await allSessions();
  check("被拒的事件一筆都沒存（sid / mixSid 不在列表）",
    Array.isArray(list) && !list.some((s) => s.sid === sid || s.sid === mixSid || s.sid === "abc"), JSON.stringify(list));
  const evs = await api(`/api/events?sid=${mixSid}`);
  check("混合那包的合法事件也沒存", evs.status === 200 && evs.data.events.length === 0);

  const hundred = Array.from({ length: 100 }, () => ev(hex32()));
  const r100 = await ingest({ events: hundred });
  check("剛好 100 筆 → 200 n:100", r100.status === 200 && r100.data?.n === 100, JSON.stringify(r100.data));
}

async function testShapes() {
  console.log("[2] 回傳格式只有密文欄位");
  const sid = hex32();
  // 用稍微未來的 ts，確保這個對話排在 overview 的前 24 個（前面測試已寫入 100 多個對話）
  const now = Date.now() + 60000;
  const sent = [ev(sid, now - 3000), ev(sid, now - 2000), ev(sid, now - 1000)];
  const r = await ingest({ events: sent });
  check("合法密文 → 200 n:3", r.status === 200 && eq(r.data, { ok: true, n: 3 }), JSON.stringify(r.data));

  const sres = await api("/api/sessions?limit=200");
  check("/api/sessions 回物件，key 只有 retention_days,sessions,usage",
    sres.status === 200 && eq(sortedKeys(sres.data), ["retention_days", "sessions", "usage"]) && Array.isArray(sres.data.sessions), JSON.stringify(sortedKeys(sres.data || {})));
  checkUsageShape("/api/sessions", sres.data.usage, { max_events: DAILY_MAX_EVENTS_DEFAULT, max_bytes: DAILY_MAX_BYTES_DEFAULT });
  check("/api/sessions retention_days 未設時 = 0", sres.data.retention_days === 0, String(sres.data.retention_days));
  const list = sres.data.sessions;
  const s = list.find((x) => x.sid === sid);
  check("/api/sessions 有這個對話", !!s);
  check("session 物件 key 只有 sid,first_ts,last_ts,n", s && eq(sortedKeys(s), ["first_ts", "last_ts", "n", "sid"]), s && JSON.stringify(s));
  check("session first_ts/last_ts/n 正確", s && s.first_ts === now - 3000 && s.last_ts === now - 1000 && s.n === 3, s && JSON.stringify(s));
  check("/api/sessions 依 last_ts 由新到舊", list.every((x, i) => i === 0 || list[i - 1].last_ts >= x.last_ts));
  const sinceList = (await api(`/api/sessions?since=${now - 1000}&limit=200`)).data.sessions;
  check("/api/sessions since 篩選", sinceList.every((x) => x.last_ts >= now - 1000) && sinceList.some((x) => x.sid === sid));
  const sinceList2 = (await api(`/api/sessions?since=${now}&limit=200`)).data.sessions;
  check("/api/sessions since 大於 last_ts 時不回這個對話", !sinceList2.some((x) => x.sid === sid));
  check("/api/sessions limit=1 只回 1 筆", (await api("/api/sessions?limit=1")).data.sessions.length === 1);
  const junk = await api("/api/sessions?limit=abc&since=xyz");
  check("/api/sessions 非數字參數不會壞（用預設）", junk.status === 200 && Array.isArray(junk.data.sessions) && junk.data.sessions.length <= 50);
  check("/api/sessions limit 超出範圍被夾住", (await api("/api/sessions?limit=99999")).data.sessions.length <= 200);

  const ov = await api("/api/overview");
  check("/api/overview 200 且 key 只有 now,retention_days,sessions,truncated,usage",
    ov.status === 200 && eq(sortedKeys(ov.data), ["now", "retention_days", "sessions", "truncated", "usage"]), JSON.stringify(sortedKeys(ov.data || {})));
  checkUsageShape("/api/overview", ov.data.usage, { max_events: DAILY_MAX_EVENTS_DEFAULT, max_bytes: DAILY_MAX_BYTES_DEFAULT });
  check("/api/overview usage 與 /api/sessions 同一份用量", ov.data.usage.events === sres.data.usage.events && ov.data.usage.bytes === sres.data.usage.bytes);
  check("/api/overview now 是數字", typeof ov.data.now === "number");
  check("/api/overview retention_days 未設時 = 0、truncated=false", ov.data.retention_days === 0 && ov.data.truncated === false);
  check("/api/overview 最多 24 個對話", ov.data.sessions.length <= 24);
  const os = ov.data.sessions.find((x) => x.sid === sid);
  check("/api/overview 有這個對話", !!os);
  check("overview session key 只有 sid,first_ts,last_ts,n,reset,skipped,events",
    os && eq(sortedKeys(os), ["events", "first_ts", "last_ts", "n", "reset", "sid", "skipped"]), os && JSON.stringify(sortedKeys(os)));
  check("overview 沒有 after 時 reset=true、skipped=false", os && os.reset === true && os.skipped === false);
  check("overview n/first_ts/last_ts 是 sessions_v2 的值", os && os.n === 3 && os.first_ts === now - 3000 && os.last_ts === now - 1000);
  check("overview 事件 key 只有 id,ts,blob", os && os.events.every((e) => eq(sortedKeys(e), ["blob", "id", "ts"])));
  check("overview 事件 blob 原樣、依 id 由舊到新",
    os && eq(os.events.map((e) => e.blob), sent.map((e) => e.blob)) && os.events.every((e, i) => i === 0 || os.events[i - 1].id < e.id));
  const ov1 = (await api("/api/overview?per=1")).data.sessions.find((x) => x.sid === sid);
  check("overview per=1 只回最後 1 筆", ov1 && ov1.events.length === 1 && ov1.events[0].blob === sent[2].blob);
  const ovJunk = await api("/api/overview?hours=NaN&per=-3");
  check("overview 非數字 / 超範圍參數不會壞", ovJunk.status === 200 && ovJunk.data.sessions.every((x) => x.events.length <= 1));

  const evs = await api(`/api/events?sid=${sid}`);
  check("/api/events key 只有 events,next_after_id,more", evs.status === 200 && eq(sortedKeys(evs.data), ["events", "more", "next_after_id"]));
  check("/api/events 事件 key 只有 id,ts,blob", evs.data.events.every((e) => eq(sortedKeys(e), ["blob", "id", "ts"])));
  check("/api/events blob 原樣相同、ts 相同", eq(evs.data.events.map((e) => [e.ts, e.blob]), sent.map((e) => [e.ts, e.blob])));
}

async function testPaging() {
  console.log("[3] /api/events 分頁與篩選");
  const sid = hex32();
  const base = Date.now() - 100000;
  const sent = Array.from({ length: 7 }, (_, i) => ev(sid, base + i * 1000));
  check("寫入 7 筆", (await ingest({ events: sent })).status === 200);

  const p1 = (await api(`/api/events?sid=${sid}&limit=3`)).data;
  check("第 1 頁 3 筆、more=true", p1.events.length === 3 && p1.more === true, JSON.stringify(p1));
  check("第 1 頁 next_after_id = 最後一筆 id", p1.next_after_id === p1.events[2].id);
  const p2 = (await api(`/api/events?sid=${sid}&limit=3&after_id=${p1.next_after_id}`)).data;
  check("第 2 頁 3 筆、more=true、接得上", p2.events.length === 3 && p2.more === true && p2.events[0].id > p1.next_after_id);
  const p3 = (await api(`/api/events?sid=${sid}&limit=3&after_id=${p2.next_after_id}`)).data;
  check("第 3 頁 1 筆、more=false", p3.events.length === 1 && p3.more === false, JSON.stringify(p3));
  const all = [...p1.events, ...p2.events, ...p3.events];
  check("三頁合起來 = 寫入的 7 筆（順序、blob 都對）", eq(all.map((e) => e.blob), sent.map((e) => e.blob)));
  const p4 = (await api(`/api/events?sid=${sid}&limit=3&after_id=${p3.next_after_id}`)).data;
  check("沒資料時 events=[]、next_after_id=傳入的 after_id、more=false",
    p4.events.length === 0 && p4.next_after_id === p3.next_after_id && p4.more === false, JSON.stringify(p4));
  const exact = (await api(`/api/events?sid=${sid}&limit=7`)).data;
  check("limit 剛好等於筆數時 more=false", exact.events.length === 7 && exact.more === false);

  const ft = (await api(`/api/events?sid=${sid}&from=${base + 2000}&to=${base + 4000}`)).data;
  check("from/to 篩選（含邊界）", eq(ft.events.map((e) => e.ts), [base + 2000, base + 3000, base + 4000]), JSON.stringify(ft.events.map((e) => e.ts)));
  const f = (await api(`/api/events?sid=${sid}&from=${base + 5000}`)).data;
  check("只有 from", eq(f.events.map((e) => e.ts), [base + 5000, base + 6000]));
  const t = (await api(`/api/events?sid=${sid}&to=${base}`)).data;
  check("只有 to", eq(t.events.map((e) => e.ts), [base]));
  const fp = (await api(`/api/events?sid=${sid}&from=${base + 1000}&limit=2`)).data;
  check("from + 分頁：more 只算符合條件的", fp.events.length === 2 && fp.more === true);
  const fp2 = (await api(`/api/events?sid=${sid}&to=${base + 1000}&limit=2`)).data;
  check("to + limit 剛好：more=false", fp2.events.length === 2 && fp2.more === false);
  const junk = await api(`/api/events?sid=${sid}&after_id=abc&from=x&to=y&limit=zz`);
  check("非數字參數 → 用預設、不會壞", junk.status === 200 && junk.data.events.length === 7 && junk.data.next_after_id === all[6].id);

  check("沒有 sid → 400", (await api("/api/events")).status === 400);
  check("sid 大寫 → 400", (await api(`/api/events?sid=${"A".repeat(32)}`)).status === 400);
  check("sid 不合格 → 400", (await api("/api/events?sid=../../etc")).status === 400);
  check("舊參數 session= 不再接受 → 400", (await api(`/api/events?session=${sid}`)).status === 400);
  const other = (await api(`/api/events?sid=${hex32()}`)).data;
  check("不存在的 sid → 空結果", other.events.length === 0 && other.more === false && other.next_after_id === 0);
}

async function testCspAndAuth() {
  console.log("[5] GET / 的 CSP 與安全 header；[6] 未授權");
  const login = await fetch(`${BASE}/`);
  const loginBody = await login.text();
  check("未登入 GET / → 401 登入頁", login.status === 401 && loginBody.includes("<form"));
  check("登入頁 <html lang=\"zh-Hant\" translate=\"no\">", loginBody.includes('<html lang="zh-Hant" translate="no">'));
  check("登入頁有 <meta name=\"google\" content=\"notranslate\">", loginBody.includes('<meta name="google" content="notranslate">'));
  const lcsp = login.headers.get("content-security-policy") || "";
  check("登入頁 CSP 正確",
    lcsp === "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'", lcsp);
  check("登入頁 nosniff / no-referrer / no-store",
    login.headers.get("x-content-type-options") === "nosniff" && login.headers.get("referrer-policy") === "no-referrer" &&
      (login.headers.get("cache-control") || "").includes("no-store"));
  check("錯的 ?k= → 401", (await fetch(`${BASE}/?k=wrong`, { redirect: "manual" })).status === 401);

  const r302 = await fetch(`${BASE}/?k=${encodeURIComponent(VIEW)}`, { redirect: "manual" });
  const setCookie = r302.headers.get("set-cookie") || "";
  check("?k= 正確 → 302 到 /", r302.status === 302 && r302.headers.get("location") === "/");
  check("302 設 cookie office_k（HttpOnly; Secure; SameSite=Lax）",
    setCookie.startsWith(`office_k=${encodeURIComponent(VIEW)};`) && /HttpOnly/.test(setCookie) && /Secure/.test(setCookie) && /SameSite=Lax/.test(setCookie));

  const nonces = [];
  for (let i = 0; i < 2; i++) {
    const r = await fetch(`${BASE}/`, { headers: { cookie: `office_k=${encodeURIComponent(VIEW)}` } });
    const body = await r.text();
    const csp = r.headers.get("content-security-policy") || "";
    const m = csp.match(/^default-src 'none'; script-src 'nonce-([^']+)'; style-src 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; base-uri 'none'; form-action 'self'; frame-ancestors 'none'$/);
    check(`#${i + 1} cookie 登入 GET / → 200`, r.status === 200);
    check(`#${i + 1} CSP 格式完全符合`, !!m, csp);
    const nonce = m ? m[1] : "";
    nonces.push(nonce);
    check(`#${i + 1} nonce 是 16 bytes 的標準 base64`, /^[A-Za-z0-9+/]{22}==$/.test(nonce) && Buffer.from(nonce, "base64").length === 16, nonce);
    check(`#${i + 1} 內文不含 __CSP_NONCE__`, !body.includes("__CSP_NONCE__"));
    check(`#${i + 1} 內文不含 /*__OFFICE_CONFIG__*/`, !body.includes("/*__OFFICE_CONFIG__*/"));
    check(`#${i + 1} 已注入 window.OFFICE_ROSTER`, body.includes("window.OFFICE_ROSTER="));
    const rosterChunk = body.slice(body.indexOf("window.OFFICE_ROSTER="), body.indexOf("</script>", body.indexOf("window.OFFICE_ROSTER=")));
    check(`#${i + 1} roster JSON 中沒有原樣的 '<'`, !rosterChunk.includes("<"));
    check(`#${i + 1} Referrer-Policy: no-referrer`, r.headers.get("referrer-policy") === "no-referrer");
    check(`#${i + 1} X-Content-Type-Options: nosniff`, r.headers.get("x-content-type-options") === "nosniff");
    check(`#${i + 1} Cache-Control: no-store`, (r.headers.get("cache-control") || "").includes("no-store"));
    if (nonce && body.includes(`nonce="${nonce}"`)) check(`#${i + 1} 頁面內 nonce 屬性與 header 一致`, true);
  }
  check("兩次請求的 nonce 不同", nonces[0] && nonces[1] && nonces[0] !== nonces[1]);

  for (const p of ["/api/sessions", "/api/overview", `/api/events?sid=${hex32()}`]) {
    const r = await api(p, { auth: false });
    check(`未授權 ${p.split("?")[0]} → 401 JSON`, r.status === 401 && r.data?.error === "unauthorized" &&
      (r.headers.get("content-type") || "").startsWith("application/json"));
    check(`  ${p.split("?")[0]} 401 也有 nosniff`, r.headers.get("x-content-type-options") === "nosniff");
  }
  const badCookie = await fetch(`${BASE}/api/sessions`, { headers: { cookie: "office_k=wrong" } });
  check("錯的 cookie → 401", badCookie.status === 401);
  const viaK = await fetch(`${BASE}/api/sessions?k=${encodeURIComponent(VIEW)}`);
  check("/api 用 ?k= 也可以", viaK.status === 200);
  const okJson = await api("/api/sessions");
  check("JSON 回應帶 nosniff", okJson.headers.get("x-content-type-options") === "nosniff");
}

// ---------- 單元測試：src/limits.js（不需要 wrangler） ----------
function testLimitsUnit() {
  console.log("[0] src/limits.js 單元測試");
  check("MAX_BLOB_CHARS = 32800", MAX_BLOB_CHARS === 32800);
  check("MAX_SKEW_MS = 600000", MAX_SKEW_MS === 600000);
  check("OVERVIEW_MAX_CHARS = 4000000", OVERVIEW_MAX_CHARS === 4000000);
  check("DAILY 預設 5000 / 25000000", DAILY_MAX_EVENTS_DEFAULT === 5000 && DAILY_MAX_BYTES_DEFAULT === 25000000);

  const D = 777;
  const good = [["5", 5], [" 7 ", 7], ["\t12\n", 12], ["007", 7], [5, 5], ["200000000", 200000000], ["9007199254740991", 9007199254740991]];
  for (const [v, want] of good) {
    check(`parsePositiveIntVar(${JSON.stringify(v)}) = ${want}`, parsePositiveIntVar(v, D) === want, String(parsePositiveIntVar(v, D)));
  }
  const bad = [undefined, null, "", "   ", "0", "00", 0, "-1", -1, "1.5", 1.5, "1e5", 1e21, "abc", "30d", "+5", "5 5", "0x10",
    "9007199254740992", "99999999999999999999", NaN, Infinity, true, {}, ["5"]];
  for (const v of bad) {
    const label = typeof v === "number" || typeof v === "string" ? JSON.stringify(v) ?? String(v) : String(v);
    check(`parsePositiveIntVar(${label}) → 預設`, parsePositiveIntVar(v, D) === D, String(parsePositiveIntVar(v, D)));
  }
  check("parseRetentionDays(\"30\") = 30", parseRetentionDays("30") === 30);
  check("parseRetentionDays(30)（toml 寫成數字）= 30", parseRetentionDays(30) === 30);
  check("parseRetentionDays(\" 1 \") = 1", parseRetentionDays(" 1 ") === 1);
  for (const v of [undefined, null, "", "0", 0, "-1", -3, "1.5", 1.5, "30d", "abc", "1e5"]) {
    check(`parseRetentionDays(${JSON.stringify(v) ?? String(v)}) = 0（永久）`, parseRetentionDays(v) === 0);
  }

  const a = hex32();
  const b = hex32();
  const pa = (v) => JSON.stringify([...parseAfter(v)]);
  check("parseAfter(null / undefined / \"\") → 空", pa(null) === "[]" && pa(undefined) === "[]" && pa("") === "[]");
  check("parseAfter 兩組合法", pa(`${a}:5,${b}:0`) === JSON.stringify([[a, 5], [b, 0]]));
  check("parseAfter 格式不合的組忽略（大寫、少一位、id 非整數、負數、空白、多冒號）",
    pa(`${a.toUpperCase()}:1,${a.slice(1)}:1,${a}:1.5,${a}:-1, ${a}:2,${a}:3:4,${a}:,:5,${b}:9`) === JSON.stringify([[b, 9]]),
    pa(`${a.toUpperCase()}:1,${a.slice(1)}:1,${a}:1.5,${a}:-1, ${a}:2,${a}:3:4,${a}:,:5,${b}:9`));
  check("parseAfter id 超過安全整數 → 忽略", pa(`${a}:9007199254740993`) === "[]");
  check("parseAfter id = MAX_SAFE_INTEGER → 接受", pa(`${a}:9007199254740991`) === JSON.stringify([[a, 9007199254740991]]));
  check("parseAfter 同 sid 以最後一個為準", parseAfter(`${a}:1,${b}:2,${a}:7`).get(a) === 7 && parseAfter(`${a}:1,${b}:2,${a}:7`).size === 2);
  const fillers = Array.from({ length: 23 }, () => `${hex32()}:1`);
  check("parseAfter 第 24 組有算", parseAfter([...fillers, `${a}:3`].join(",")).get(a) === 3);
  check("parseAfter 第 25 組不算", !parseAfter([...fillers, "junk", `${a}:3`].join(",")).has(a));
  check("parseAfter 不合格的組也佔名額（只看前 24 組）", parseAfter([...fillers, "junk", `${a}:3`].join(",")).size === 23);
  check("parseAfter 非字串 → 空", parseAfter(123).size === 0);

  check("utcDay(0) = 1970-01-01", utcDay(0) === "1970-01-01");
  check("utcDay 用 UTC：2026-12-07T23:59:59.999Z → 2026-12-07", utcDay(Date.UTC(2026, 11, 7, 23, 59, 59, 999)) === "2026-12-07");
  check("utcDay 用 UTC：2026-12-08T00:00:00Z → 2026-12-08", utcDay(Date.UTC(2026, 11, 8)) === "2026-12-08");
}

// ---------- ts 範圍（±10 分鐘） ----------
async function testTsRange() {
  console.log("[7] ts 必須在伺服器時間 ±10 分鐘內");
  const sid = hex32();
  const plus = await ingest({ events: [ev(sid, Date.now() + 11 * MIN)] });
  check("ts = 現在 + 11 分 → 400 {error:\"ts out of range\",index:0}",
    plus.status === 400 && eq(plus.data, { error: "ts out of range", index: 0 }), JSON.stringify(plus.data));
  const minus = await ingest({ events: [ev(sid, Date.now() - 11 * MIN)] });
  check("ts = 現在 − 11 分 → 400 {error:\"ts out of range\",index:0}",
    minus.status === 400 && eq(minus.data, { error: "ts out of range", index: 0 }), JSON.stringify(minus.data));
  const ancient = await ingest({ events: [ev(sid, 1)] });
  check("ts = 1（格式合法但太舊）→ 400 ts out of range", ancient.status === 400 && ancient.data?.error === "ts out of range");
  const mixed = await ingest({ events: [ev(sid), ev(sid), ev(sid, Date.now() - 30 * DAY), ev(sid)] });
  check("混合包第 2 筆（0 起算）超範圍 → 400 index=2",
    mixed.status === 400 && eq(mixed.data, { error: "ts out of range", index: 2 }), JSON.stringify(mixed.data));
  const order = await ingest({ events: [ev(sid), { ...ev(sid), sid: "bad" }, ev(sid, Date.now() + 20 * MIN)] });
  check("先遇到格式不合的那筆 → invalid event index=1", order.status === 400 && eq(order.data, { error: "invalid event", index: 1 }),
    JSON.stringify(order.data));
  check("以上被拒的包一筆都沒存", (await api(`/api/events?sid=${sid}`)).data.events.length === 0 &&
    !(await allSessions()).some((x) => x.sid === sid));
  const okSid = hex32();
  const inRange = await ingest({ events: [ev(okSid, Date.now() + 9 * MIN), ev(okSid, Date.now() - 9 * MIN)] });
  check("ts = 現在 ±9 分 → 200 {ok:true,n:2}", inRange.status === 200 && eq(inRange.data, { ok: true, n: 2 }), JSON.stringify(inRange.data));
}

// ---------- /api/overview 增量（after） ----------
async function testOverviewIncremental() {
  console.log("[8] /api/overview 增量（after）");
  const A = hex32();
  const B = hex32();
  // 用未來幾分鐘的 ts 讓這兩個對話排在前 24 個（比 [7] 的 +9 分事件晚寫入，時間點不同不互相影響）
  const t0 = Date.now() + 3 * MIN;
  const sentA = Array.from({ length: 5 }, (_, i) => ev(A, t0 + i));
  check("A 寫入 5 筆", (await ingest({ events: sentA })).status === 200);
  check("B 寫入 2 筆", (await ingest({ events: [ev(B, t0 - 10), ev(B, t0 - 5)] })).status === 200);
  const ovGet = async (qs) => (await api(`/api/overview?hours=1&${qs}`)).data;
  const find = (ov, sid) => ov.sessions.find((x) => x.sid === sid);

  let ov = await ovGet("per=3");
  let a = find(ov, A);
  check("沒有 after：A reset=true、回最後 3 筆（舊到新）",
    a && a.reset === true && a.skipped === false && eq(a.events.map((e) => e.blob), sentA.slice(2).map((e) => e.blob)), a && JSON.stringify(a.events.map((e) => e.id)));
  check("回傳 n=5、last_ts、first_ts、retention_days=0、truncated=false",
    a && a.n === 5 && a.last_ts === t0 + 4 && a.first_ts === t0 && ov.retention_days === 0 && ov.truncated === false);
  check("沒截斷時所有對話 skipped=false", ov.sessions.every((x) => x.skipped === false));
  let lastId = a.events[a.events.length - 1].id;

  ov = await ovGet(`per=3&after=${A}:${lastId}`);
  a = find(ov, A);
  check("after=最後 id、沒新事件 → events=[]、reset=false", a && a.events.length === 0 && a.reset === false && a.skipped === false, a && JSON.stringify(a));
  const b = find(ov, B);
  check("同一次回應中 sid 不在 after 的 B → reset=true、最後 per 筆", b && b.reset === true && b.events.length === 2);

  const more2 = [ev(A, t0 + 5), ev(A, t0 + 6)];
  check("A 再寫 2 筆", (await ingest({ events: more2 })).status === 200);
  ov = await ovGet(`per=3&after=${A}:${lastId}`);
  a = find(ov, A);
  check("有 2 筆新事件 → 只回這 2 筆（舊到新）、reset=false",
    a && a.reset === false && eq(a.events.map((e) => e.blob), more2.map((e) => e.blob)) && a.events.every((e) => e.id > lastId));
  check("n=7、last_ts 更新", a && a.n === 7 && a.last_ts === t0 + 6);
  lastId = a.events[a.events.length - 1].id;

  const more4 = Array.from({ length: 4 }, (_, i) => ev(A, t0 + 7 + i));
  check("A 再寫 4 筆", (await ingest({ events: more4 })).status === 200);
  ov = await ovGet(`per=3&after=${A}:${lastId}`);
  a = find(ov, A);
  check("新事件 4 筆 > per=3 → reset=true、只回最新 3 筆（舊到新）",
    a && a.reset === true && eq(a.events.map((e) => e.blob), more4.slice(1).map((e) => e.blob)), a && JSON.stringify(a.events.length));
  ov = await ovGet(`per=4&after=${A}:${lastId}`);
  a = find(ov, A);
  check("新事件 4 筆 = per=4 → reset=false、4 筆全回", a && a.reset === false && eq(a.events.map((e) => e.blob), more4.map((e) => e.blob)));
  lastId = a.events[a.events.length - 1].id;

  ov = await ovGet(`per=3&after=XYZ,${A.toUpperCase()}:1,${A}:abc,${hex32()}:-1,,${A}:${lastId}`);
  a = find(ov, A);
  check("格式不合的組被忽略、合法的那組照用", ov && a && a.reset === false && a.events.length === 0, a && JSON.stringify(a));
  ov = await ovGet(`per=3&after=${A}:1.5`);
  a = find(ov, A);
  check("A 只有不合格的組 → 視為不在 after：reset=true、最後 3 筆", a && a.reset === true && eq(a.events.map((e) => e.blob), more4.slice(1).map((e) => e.blob)));
  ov = await ovGet(`per=3&after=${A}:9007199254740993`);
  a = find(ov, A);
  check("id 超過安全整數 → 忽略（reset=true）", a && a.reset === true && a.events.length === 3);
  ov = await ovGet(`per=3&after=${A}:0,${A}:${lastId}`);
  a = find(ov, A);
  check("同 sid 重複以最後一個為準", a && a.reset === false && a.events.length === 0);
  ov = await ovGet(`per=3&after=${A}:${lastId},${A}:0`);
  a = find(ov, A);
  check("同 sid 重複以最後一個為準（反過來：after=0 → 11 筆 > 3 → reset=true）", a && a.reset === true && a.events.length === 3);

  const fillers = Array.from({ length: 23 }, () => `${hex32()}:1`);
  ov = await ovGet(`per=3&after=${[...fillers, `${A}:${lastId}`].join(",")}`);
  a = find(ov, A);
  check("A 在第 24 組 → 有算（events=[]、reset=false）", a && a.reset === false && a.events.length === 0);
  ov = await ovGet(`per=3&after=${[...fillers, "junk", `${A}:${lastId}`].join(",")}`);
  a = find(ov, A);
  check("A 在第 25 組 → 不算（reset=true、最後 3 筆）", a && a.reset === true && a.events.length === 3);
  const unknown = await api(`/api/overview?after=${hex32()}:5`);
  check("after 裡的 sid 不存在 → 不影響（200）", unknown.status === 200 && unknown.data.truncated === false);
}

// ---------- /api/overview 大小上限 ----------
async function testOverviewSizeCap() {
  console.log("[9] /api/overview 大小上限 4,000,000 字元");
  const S = hex32();
  const base = Date.now() + 9 * MIN + 30 * 1000; // 比前面所有測試都新 → 排第一；仍在 +10 分內
  const sent = Array.from({ length: 130 }, (_, i) => ev(S, base + i, blob(24600 - 45)));
  check("（前提）每筆 32800 字元", sent.every((e) => e.blob.length === 32800));
  const r1 = await ingest({ events: sent.slice(0, 65) });
  const r2 = await ingest({ events: sent.slice(65) });
  check("分兩包寫入 130 筆 → 200", r1.status === 200 && r2.status === 200 && r1.data?.n === 65 && r2.data?.n === 65,
    JSON.stringify([r1.status, r2.status]));
  const ov = (await api("/api/overview?per=300")).data;
  const first = ov.sessions[0];
  check("這個對話排第一", first && first.sid === S);
  check("回 121 筆（121×32800=3,968,800 ≤ 4,000,000）", first && first.events.length === 121, first && String(first.events.length));
  check("reset=true、skipped=false、truncated=true", first && first.reset === true && first.skipped === false && ov.truncated === true);
  check("回的是最新 121 筆（舊到新）", first && eq(first.events.map((e) => e.blob), sent.slice(9).map((e) => e.blob)));
  check("n=130、last_ts 是最後一筆", first && first.n === 130 && first.last_ts === base + 129);
  const rest = ov.sessions.slice(1);
  check("之後還有其他對話（前提）", rest.length > 0);
  check("之後的對話 skipped=true、events=[]、reset=false",
    rest.every((x) => x.skipped === true && x.events.length === 0 && x.reset === false), JSON.stringify(rest.slice(0, 2)));
  check("之後的對話仍有 n/last_ts", rest.every((x) => Number.isSafeInteger(x.n) && Number.isSafeInteger(x.last_ts)));
  const total = ov.sessions.reduce((sum, x) => sum + x.events.reduce((t, e) => t + e.blob.length, 0), 0);
  check("blob 總字元 ≤ 4,000,000", total <= 4000000, String(total));
  const ov2 = (await api("/api/overview?per=100")).data;
  check("per=100（3,280,000 字元）→ 不截斷", ov2.truncated === false && ov2.sessions[0].events.length === 100 && ov2.sessions[0].skipped === false);
}

// ---------- 保留 ----------
// 舊事件不能直接送（ts 只接受 ±10 分），所以 phase1 送「現在」的事件，停機後直接改 DO 的 SQLite 把 ts 往回改 30 天。
async function retentionPhase1(ctx) {
  console.log("[4a] 保留測試：先寫入現在的事件");
  const now = Date.now();
  ctx.oldSid = hex32(); // 只有舊事件
  ctx.mixSid = hex32(); // 舊 + 新
  ctx.oldBlob = blob();
  ctx.oldTs = now - 3000;
  ctx.mixOld = ev(ctx.mixSid, now - 2000);
  ctx.mixNew = ev(ctx.mixSid, now - 1000);
  const r = await ingest({ events: [ev(ctx.oldSid, ctx.oldTs, ctx.oldBlob), ctx.mixOld, ctx.mixNew] });
  check("寫入 3 筆 → 200", r.status === 200);
  const s = (await allSessions()).find((x) => x.sid === ctx.mixSid);
  check("混合對話 n=2", s && s.n === 2 && s.first_ts === ctx.mixOld.ts);
}

function findSqliteFiles(dir) {
  const out = [];
  for (const d of readdirSync(dir, { withFileTypes: true })) {
    const p = join(dir, d.name);
    if (d.isDirectory()) out.push(...findSqliteFiles(p));
    else if (d.isFile() && d.name.endsWith(".sqlite")) out.push(p);
  }
  return out;
}

// 停機狀態下把 oldSid 的全部事件、mixOld 那一筆的 ts 往回改 30 天，並重算這兩個對話的 sessions_v2。
async function shiftOldEvents(persist, ctx) {
  const shift = 30 * DAY;
  const stmts = [
    ["UPDATE events_v2 SET ts = ts - ? WHERE sid = ?", [shift, ctx.oldSid]],
    ["UPDATE events_v2 SET ts = ts - ? WHERE sid = ? AND blob = ?", [shift, ctx.mixSid, ctx.mixOld.blob]],
    [`UPDATE sessions_v2 SET
        first_ts = (SELECT MIN(ts) FROM events_v2 e WHERE e.sid = sessions_v2.sid),
        last_ts  = (SELECT MAX(ts) FROM events_v2 e WHERE e.sid = sessions_v2.sid)
      WHERE sid IN (?, ?)`, [ctx.oldSid, ctx.mixSid]],
  ];
  const files = findSqliteFiles(persist);
  let done = 0;
  let sqlite = null;
  try { sqlite = await import("node:sqlite"); } catch {}
  for (const f of files) {
    if (sqlite) {
      const db = new sqlite.DatabaseSync(f);
      try {
        const has = db.prepare("SELECT 1 AS x FROM sqlite_master WHERE type='table' AND name='events_v2'").get();
        if (!has) continue;
        db.exec("BEGIN");
        for (const [q, args] of stmts) db.prepare(q).run(...args);
        db.exec("COMMIT");
        done++;
      } finally { db.close(); }
    } else {
      // 沒有 node:sqlite 時改用 python3 的 sqlite3（子程序環境已拿掉正式的 OFFICE_INGEST_*）
      const py = `import json,sqlite3,sys
f,stmts=sys.argv[1],json.loads(sys.argv[2])
c=sqlite3.connect(f)
if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='events_v2'").fetchone(): print("skip"); sys.exit(0)
with c:
    for q,a in stmts: c.execute(q,a)
print("done")`;
      const r = spawnSync("python3", ["-I", "-c", py, f, JSON.stringify(stmts)], { env: childEnv(), encoding: "utf8" });
      if (r.status !== 0) throw new Error(`python3 改 SQLite 失敗：${r.stderr}`);
      if (r.stdout.trim() === "done") done++;
    }
  }
  if (done !== 1) throw new Error(`找到 ${done} 個含 events_v2 的 SQLite 檔（預期 1 個）：${files.join(", ")}`);
  ctx.oldTs -= shift;
  ctx.mixOld = { ...ctx.mixOld, ts: ctx.mixOld.ts - shift };
}

// RETENTION_DAYS="30d"（不合法 → 永久）、DAILY_* 不合法（→ 預設）
async function retentionPhaseInvalid(ctx) {
  ctx.bulkSid = hex32();
  console.log("[4b] RETENTION_DAYS=\"30d\"、DAILY_MAX_EVENTS=\"-1\"、DAILY_MAX_BYTES=\"1.5\" 重啟後");
  const old = (await api(`/api/events?sid=${ctx.oldSid}`)).data;
  check("（前提）SQLite 改動生效：舊事件 ts 已是 30 天前", old.events.length === 1 && old.events[0].ts === ctx.oldTs, JSON.stringify(old.events.map((e) => e.ts)));
  const sres = (await api("/api/sessions?limit=200")).data;
  check("RETENTION_DAYS=\"30d\" → /api/sessions retention_days = 0", sres.retention_days === 0, String(sres.retention_days));
  check("RETENTION_DAYS=\"30d\" → /api/overview retention_days = 0", (await api("/api/overview")).data.retention_days === 0);
  const mix = sres.sessions.find((x) => x.sid === ctx.mixSid);
  check("（前提）混合對話 first_ts 已是 30 天前", mix && mix.first_ts === ctx.mixOld.ts);
  const batch = Array.from({ length: 100 }, () => ev(ctx.bulkSid)); // 同一個對話，避免對話總數超過 /api/sessions 的 limit 200
  const r = await ingest({ events: batch });
  check("DAILY_* 不合法時用預設值：寫入 100 筆 → 200", r.status === 200 && eq(r.data, { ok: true, n: 100 }), JSON.stringify(r.data));
  const old2 = (await api(`/api/events?sid=${ctx.oldSid}`)).data;
  check("RETENTION_DAYS=\"30d\" 視為永久：ingest 後 30 天前的事件還在", old2.events.length === 1 && old2.events[0].blob === ctx.oldBlob);
  const mix2 = (await allSessions()).find((x) => x.sid === ctx.mixSid);
  check("混合對話仍是 n=2", mix2 && mix2.n === 2);
}

async function retentionPhase2(ctx) {
  console.log("[4c] RETENTION_DAYS=1 重啟後");
  const sres = (await api("/api/sessions?limit=200")).data;
  check("RETENTION_DAYS=1 → /api/sessions retention_days = 1", sres.retention_days === 1, String(sres.retention_days));
  check("RETENTION_DAYS=1 → /api/overview retention_days = 1", (await api("/api/overview")).data.retention_days === 1);
  const oldBefore = (await api(`/api/events?sid=${ctx.oldSid}`)).data;
  check("重啟後、ingest 前舊事件還在（清理只在 ingest 後跑）", oldBefore.events.length === 1);
  const newSid = hex32();
  const newBlob = blob();
  const r = await ingest({ events: [ev(newSid, Date.now(), newBlob)] });
  check("ingest 一筆新事件 → 200", r.status === 200);
  const old = (await api(`/api/events?sid=${ctx.oldSid}`)).data;
  check("30 天前的事件被刪", old.events.length === 0);
  const list = await allSessions();
  check("（前提）對話總數 < 200，下一項「不在列表」才有意義", list.length < 200, String(list.length));
  check("只有舊事件的對話從 sessions 消失", !list.some((x) => x.sid === ctx.oldSid));
  const mix = list.find((x) => x.sid === ctx.mixSid);
  check("混合對話被修正：n=1、first_ts=last_ts=新事件的 ts",
    mix && mix.n === 1 && mix.first_ts === ctx.mixNew.ts && mix.last_ts === ctx.mixNew.ts, mix && JSON.stringify(mix));
  const mixEv = (await api(`/api/events?sid=${ctx.mixSid}`)).data;
  check("混合對話只剩新事件", mixEv.events.length === 1 && mixEv.events[0].blob === ctx.mixNew.blob);
  const nw = (await api(`/api/events?sid=${newSid}`)).data;
  check("新事件還在", nw.events.length === 1 && nw.events[0].blob === newBlob);
  const ov = (await api("/api/overview?hours=336")).data;
  check("overview 不再出現被刪的對話", !ov.sessions.some((x) => x.sid === ctx.oldSid));
}

// ---------- 每日上限（各用一個乾淨的資料夾，今天的用量從 0 開始） ----------
const notStored = async (sid) =>
  (await api(`/api/events?sid=${sid}`)).data.events.length === 0 && !(await allSessions()).some((x) => x.sid === sid);

async function testDailyEvents() {
  console.log("[10a] DAILY_MAX_EVENTS=5（DAILY_MAX_BYTES=\"abc\" → 預設）");
  const s1 = hex32();
  const u0 = (await api("/api/sessions")).data.usage;
  checkUsageShape("還沒收任何事件", u0, { events: 0, bytes: 0, max_events: 5, max_bytes: DAILY_MAX_BYTES_DEFAULT, last_limited_ts: null, last_write_error_ts: null });
  const first = [ev(s1), ev(s1), ev(s1)];
  const r1 = await ingest({ events: first });
  check("第 1 包 3 筆 → 200 {ok:true,n:3}", r1.status === 200 && eq(r1.data, { ok: true, n: 3 }), JSON.stringify(r1.data));
  const firstBytes = first.reduce((n, e) => n + e.blob.length, 0);
  const u1s = (await api("/api/sessions")).data.usage;
  const u1o = (await api("/api/overview")).data.usage;
  checkUsageShape("/api/sessions 收 3 筆後", u1s, { events: 3, bytes: firstBytes, last_limited_ts: null });
  checkUsageShape("/api/overview 收 3 筆後", u1o, { events: 3, bytes: firstBytes, max_events: 5, last_limited_ts: null });
  const s2 = hex32();
  const r2 = await ingest({ events: [ev(s2), ev(s2), ev(s2)] });
  const before429 = Date.now();
  check("第 2 包 3 筆（累計 6 > 5）→ 429 {error:\"daily limit\"}", r2.status === 429 && eq(r2.data, { error: "daily limit" }), JSON.stringify([r2.status, r2.data]));
  const u2s = (await api("/api/sessions")).data.usage;
  const u2o = (await api("/api/overview")).data.usage;
  check("429 後 /api/sessions usage.last_limited_ts 有值（ms、約為剛才）",
    Number.isSafeInteger(u2s.last_limited_ts) && u2s.last_limited_ts >= before429 - 1000 && u2s.last_limited_ts <= Date.now() + 1000, JSON.stringify(u2s));
  check("429 後 /api/overview usage.last_limited_ts 同一個值", u2o.last_limited_ts === u2s.last_limited_ts, JSON.stringify(u2o));
  check("429 的那包不計入用量（events 仍 = 3）、last_write_error_ts 仍 null", u2s.events === 3 && u2s.bytes === firstBytes && u2s.last_write_error_ts === null);
  check("被限制的那包一筆都沒存", await notStored(s2));
  const s3 = hex32();
  const r3 = await ingest({ events: [ev(s3), ev(s3)] });
  check("第 3 包 2 筆（累計剛好 5）→ 200", r3.status === 200 && eq(r3.data, { ok: true, n: 2 }), JSON.stringify(r3.data));
  check("剛好到上限那包有存", (await api(`/api/events?sid=${s3}`)).data.events.length === 2);
  const s4 = hex32();
  const r4 = await ingest({ events: [ev(s4)] });
  check("上限已滿再送 1 筆 → 429", r4.status === 429 && eq(r4.data, { error: "daily limit" }));
  check("那 1 筆沒存", await notStored(s4));
  const empty = await ingest({ events: [] });
  check("上限已滿時空陣列仍 → 200 {ok:true,n:0}", empty.status === 200 && eq(empty.data, { ok: true, n: 0 }));
  const bad = await ingest({ events: [ev(s4, Date.now() + 20 * MIN)] });
  check("上限已滿時格式 / ts 錯誤仍先回 400", bad.status === 400 && bad.data?.error === "ts out of range");
  check("第 1 包的 3 筆還在", (await api(`/api/events?sid=${s1}`)).data.events.length === 3);
  const u3 = (await api("/api/sessions")).data.usage;
  check("最後 usage.events = 5（= max_events）", u3.events === 5 && u3.max_events === 5, JSON.stringify(u3));
}

async function testDailyBytes() {
  console.log("[10b] DAILY_MAX_BYTES=1000（DAILY_MAX_EVENTS=\"0\" → 預設）");
  const small = () => blob(16); // 61 bytes = 82 字元
  const s1 = hex32();
  const b1 = [small(), small(), small()];
  const bigOver = blob(566 - 45); // 566 bytes = 755 字元（累計會超過 1 字元的那包）
  const bigExact = blob(565 - 45); // 565 bytes = 754 字元（累計剛好用滿的那包）
  check("（前提）字元數 82 / 755 / 754", b1[0].length === 82 && bigOver.length === 755 && bigExact.length === 754);
  const r1 = await ingest({ events: b1.map((b) => ev(s1, Date.now(), b)) });
  check("第 1 包 246 字元 → 200（DAILY_MAX_EVENTS=\"0\" 沒被當成 0）", r1.status === 200 && eq(r1.data, { ok: true, n: 3 }), JSON.stringify(r1.data));
  const s2 = hex32();
  const r2 = await ingest({ events: [ev(s2, Date.now(), bigOver)] });
  check("第 2 包 755 字元（累計 1001 > 1000）→ 429", r2.status === 429 && eq(r2.data, { error: "daily limit" }), JSON.stringify([r2.status, r2.data]));
  check("被限制的那包沒存", await notStored(s2));
  const s3 = hex32();
  const r3 = await ingest({ events: [ev(s3, Date.now(), bigExact)] });
  check("第 3 包 754 字元（累計剛好 1000）→ 200", r3.status === 200 && eq(r3.data, { ok: true, n: 1 }), JSON.stringify(r3.data));
  const s4 = hex32();
  const r4 = await ingest({ events: [ev(s4, Date.now(), small())] });
  check("位元組上限已滿再送 → 429", r4.status === 429 && eq(r4.data, { error: "daily limit" }));
  check("那筆沒存", await notStored(s4));
  const u = (await api("/api/overview")).data.usage;
  checkUsageShape("位元組上限用滿後 /api/overview", u, { events: 4, bytes: 1000, max_bytes: 1000, max_events: DAILY_MAX_EVENTS_DEFAULT });
  check("位元組上限 429 後 last_limited_ts 有值", Number.isSafeInteger(u.last_limited_ts));
}

// ---------- 直接測 Durable Object（miniflare，不經 wrangler dev） ----------
// 用測試專用的子類別 TestOffice（只在這裡組進 bundle，不在 src/ 裡）：
//   probe(sql, ...args)   跑一句寫入、回傳 rowsWritten（量測每筆事件吃掉多少免費方案寫入列數）
//   failNextWrites(k)     第 k+1 次 INSERT INTO events_v2 起丟例外（模擬免費方案寫入額度 / 儲存用完）
//   failUsageRead(on)     讀 daily_usage 時丟例外（模擬讀取額度用完）
//   resetRetentionClock() 讓下一次 ingest 一定跑保留清理
// 量測依據的列數預算：wrangler.toml 的 DAILY_MAX_EVENTS 註解用同一組數字。
const ROWS_PER_EVENT_BUDGET = 8; // 寫入：events_v2 1 + 2 個索引 + sqlite_sequence 1 + sessions_v2 upsert（含 last_ts 索引）最多 3 + daily_usage 分攤
const ROWS_PER_DELETE_BUDGET = 3; // 保留清理刪一筆：本機量到 1；保守假設正式環境索引項也算（1 + 2 個索引）
const FREE_ROWS_WRITTEN_PER_DAY = 100000;

async function startMiniflare(bindings) {
  const req = createRequire(join(OFFICE_DIR, "package.json"));
  const { Miniflare, convertV4MiniflareOptions } = req("miniflare");
  const esbuild = req("esbuild");
  const entry = `export { default } from "./index.js";
import { Office } from "./index.js";
export class TestOffice extends Office {
  constructor(ctx, env) {
    super(ctx, env);
    const real = this.sql;
    this.failAfter = -1;
    this.failRead = false;
    this.sql = {
      exec: (q, ...a) => {
        if (this.failRead && /FROM daily_usage WHERE day = \\?/.test(q)) throw new Error("test: simulated read limit");
        if (this.failAfter >= 0 && q.startsWith("INSERT INTO events_v2")) {
          if (this.failAfter === 0) throw new Error("test: simulated write limit");
          this.failAfter--;
        }
        return real.exec(q, ...a);
      },
    };
  }
  probe(q, ...a) { return this.write(q, ...a); }
  failNextWrites(k) { this.failAfter = k; }
  failUsageRead(on) { this.failRead = on; }
  resetRetentionClock() { this.lastRetention = 0; }
  usageAt(limits, now) { return this.usage(limits, now); }
}`;
  const out = await esbuild.build({
    stdin: { contents: entry, resolveDir: join(OFFICE_DIR, "src"), loader: "js" },
    bundle: true, write: false, format: "esm", external: ["cloudflare:*"],
    loader: { ".html": "text", ".json": "json" }, logLevel: "silent",
  });
  const mf = new Miniflare(convertV4MiniflareOptions({
    workers: [{
      name: "office-test",
      modules: [{ type: "ESModule", path: "worker.mjs", contents: out.outputFiles[0].text }],
      compatibilityDate: "2026-10-01",
      bindings,
      durableObjects: { OFFICE: { className: "TestOffice", useSQLite: true } },
    }],
  }));
  await mf.ready;
  return mf;
}

async function testDirectDO() {
  console.log("[11] 直接測 Durable Object（miniflare）：寫入列數、寫入失敗、用量");
  const mf = await startMiniflare({ INGEST_TOKEN: INGEST, VIEW_TOKEN: VIEW, DAILY_MAX_EVENTS: "6", DAILY_MAX_BYTES: "1000000" });
  try {
    const ns = await mf.getDurableObjectNamespace("OFFICE");
    const lim = { retentionDays: 0, maxEvents: 1e6, maxBytes: 1e9 };

    // --- 1. 每筆事件寫幾列（獨立的 DO，乾淨的資料庫） ---
    const m = ns.get(ns.idFromName("measure"));
    const now = Date.now();
    const sA = hex32();
    const one = async (sid, extra = {}) => {
      const r = await m.ingest([ev(sid, now)], { now, ...lim, ...extra });
      return r.rows_written;
    };
    const firstOfDay = await one(sA); // 新對話 + 今天第一筆（daily_usage 新增）+ sqlite_sequence 第一次
    const sameSession = await one(sA); // 既有對話、既有日
    const newSession = await one(hex32()); // 新對話、既有日
    const t10 = await m.ingest(Array.from({ length: 10 }, () => ev(sA, now)), { now, ...lim });
    const pieces = {
      events_v2: await m.probe("INSERT INTO events_v2 (ts, sid, blob) VALUES (?, ?, ?)", now, sA, blob()),
      sessUpsertNew: await m.probe("INSERT INTO sessions_v2 (sid, first_ts, last_ts, n) VALUES (?, ?, ?, 1) ON CONFLICT(sid) DO UPDATE SET last_ts = MAX(sessions_v2.last_ts, excluded.last_ts), n = sessions_v2.n + 1", hex32(), now, now),
      sessUpsertOld: await m.probe("INSERT INTO sessions_v2 (sid, first_ts, last_ts, n) VALUES (?, ?, ?, 1) ON CONFLICT(sid) DO UPDATE SET last_ts = MAX(sessions_v2.last_ts, excluded.last_ts), n = sessions_v2.n + 1", sA, now, now + 1),
    };
    console.log(`       實測 rowsWritten：1 筆（今天第一筆、新對話）=${firstOfDay}、1 筆（既有對話）=${sameSession}、1 筆（新對話）=${newSession}、` +
      `10 筆同對話一包=${t10.rows_written}；events_v2 INSERT=${pieces.events_v2}、sessions_v2 upsert 新/舊=${pieces.sessUpsertNew}/${pieces.sessUpsertOld}`);
    check("rowsWritten 量得到（> 0）", firstOfDay > 0 && sameSession > 0, JSON.stringify({ firstOfDay, sameSession }));
    check(`每筆事件寫入列數 ≤ 預算 ${ROWS_PER_EVENT_BUDGET}（新對話、既有對話、今天第一筆都算）`,
      Math.max(sameSession, newSession) <= ROWS_PER_EVENT_BUDGET && firstOfDay <= ROWS_PER_EVENT_BUDGET + 1 && t10.rows_written <= 10 * ROWS_PER_EVENT_BUDGET,
      JSON.stringify({ firstOfDay, sameSession, newSession, ten: t10.rows_written }));

    // 保留清理：塞 5 筆 40 天前的事件（ts 檢查在 Worker 端，直接呼叫 DO 不受限），再用 RETENTION_DAYS=30 觸發清理
    const old = now - 40 * DAY;
    const sOld = hex32();
    const sMix = hex32();
    await m.ingest([...Array.from({ length: 4 }, () => ev(sOld, old)), ev(sMix, old), ev(sMix, now)], { now, ...lim });
    await m.resetRetentionClock();
    const rr = await m.ingest([ev(sA, now)], { now, ...lim, retentionDays: 30 });
    const del = { events: await m.probe("DELETE FROM events_v2 WHERE id = (SELECT MIN(id) FROM events_v2)") };
    console.log(`       實測保留清理：刪 5 筆舊事件（1 個對話整個刪、1 個對話重算）共寫 ${rr.retention_rows_written} 列；單獨刪 1 筆事件=${del.events} 列`);
    check("保留清理有刪東西（retention_rows_written > 0）", rr.retention_rows_written > 0, String(rr.retention_rows_written));
    check(`刪 1 筆事件的列數 ≤ 預算 ${ROWS_PER_DELETE_BUDGET}`, del.events <= ROWS_PER_DELETE_BUDGET, String(del.events));
    check(`刪 5 筆舊事件（含對話修正）≤ 5 × (${ROWS_PER_DELETE_BUDGET}) + 2 個對話`, rr.retention_rows_written <= 5 * ROWS_PER_DELETE_BUDGET + 2, String(rr.retention_rows_written));
    const evRows = (ROWS_PER_EVENT_BUDGET + ROWS_PER_DELETE_BUDGET) * DAILY_MAX_EVENTS_DEFAULT;
    check(`DAILY_MAX_EVENTS_DEFAULT × (${ROWS_PER_EVENT_BUDGET}+${ROWS_PER_DELETE_BUDGET}) = ${evRows} ≤ 免費方案每天 ${FREE_ROWS_WRITTEN_PER_DAY} 列的 60%`,
      evRows <= FREE_ROWS_WRITTEN_PER_DAY * 0.6);

    // --- 2. 寫入失敗 → rollback、503、last_write_error_ts ---
    const o = ns.get(ns.idFromName("office")); // Worker 用的那一個
    const post = (body) => mf.dispatchFetch("http://office.test/ingest", {
      method: "POST", headers: { "content-type": "application/json", authorization: `Bearer ${INGEST}` }, body: JSON.stringify(body),
    });
    const get = async (path) => {
      const r = await mf.dispatchFetch(`http://office.test${path}`, { headers: { cookie: `office_k=${encodeURIComponent(VIEW)}` } });
      return { status: r.status, data: await r.json().catch(() => null) };
    };
    const sOk = hex32();
    const okBatch = [ev(sOk), ev(sOk)];
    const r0 = await post({ events: okBatch });
    check("（miniflare）正常寫入 2 筆 → 200", r0.status === 200);
    const okBytes = okBatch.reduce((n, e) => n + e.blob.length, 0);
    let u = (await get("/api/sessions")).data.usage;
    check("（miniflare）/api/sessions usage：events=2、bytes 正確、max_events=6、max_bytes=1000000、兩個時間都是 null",
      u && u.events === 2 && u.bytes === okBytes && u.max_events === 6 && u.max_bytes === 1000000 && u.last_limited_ts === null && u.last_write_error_ts === null,
      JSON.stringify(u));

    const sFail = hex32();
    await o.failNextWrites(1); // 第 1 筆 INSERT 成功、第 2 筆丟例外 → 整包 rollback
    const beforeFail = Date.now();
    const rf = await post({ events: [ev(sFail), ev(sFail)] });
    const rfText = await rf.text();
    await o.failNextWrites(-1);
    check("寫入丟例外 → 503 {\"error\":\"storage write failed\"}（沒有堆疊）", rf.status === 503 && rfText === JSON.stringify({ error: "storage write failed" }), `${rf.status} ${rfText}`);
    const fe = await get(`/api/events?sid=${sFail}`);
    check("寫入失敗那包整包 rollback（第 1 筆也沒存）", fe.status === 200 && fe.data.events.length === 0, JSON.stringify(fe.data));
    u = (await get("/api/sessions")).data.usage;
    const uo = (await get("/api/overview")).data.usage;
    check("寫入失敗後 usage.last_write_error_ts 有值（ms、約為剛才），兩個端點一致",
      u && Number.isSafeInteger(u.last_write_error_ts) && u.last_write_error_ts >= beforeFail - 1000 && u.last_write_error_ts <= Date.now() + 1000 &&
      uo && uo.last_write_error_ts === u.last_write_error_ts, JSON.stringify([u, uo]));
    check("寫入失敗不計入用量（events 仍 = 2）", u.events === 2 && u.bytes === okBytes);
    const rAfter = await post({ events: [ev(hex32())] });
    check("失敗之後恢復正常 → 200", rAfter.status === 200);

    // --- 3. 429 → last_limited_ts；跨 UTC 日 → null ---
    const rl = await post({ events: Array.from({ length: 4 }, () => ev(hex32())) }); // 3 + 4 > 6
    check("（miniflare）超過 DAILY_MAX_EVENTS=6 → 429", rl.status === 429);
    u = (await get("/api/overview")).data.usage;
    check("429 後 /api/overview usage.last_limited_ts 有值", u && Number.isSafeInteger(u.last_limited_ts), JSON.stringify(u));
    const limits = { maxEvents: 6, maxBytes: 1000000 };
    const today = await o.usageAt(limits, Date.now());
    const tomorrow = await o.usageAt(limits, Date.now() + DAY);
    check("同一天 usage.last_limited_ts 有值", Number.isSafeInteger(today.last_limited_ts));
    check("跨 UTC 日：last_limited_ts = null、events = 0、day 換成隔天；last_write_error_ts 不受日期影響",
      tomorrow.last_limited_ts === null && tomorrow.events === 0 && tomorrow.day === utcDay(Date.now() + DAY) &&
      tomorrow.last_write_error_ts === today.last_write_error_ts && today.last_write_error_ts !== null, JSON.stringify(tomorrow));

    // --- 4. 讀用量失敗 → usage=null，其他照常 ---
    await o.failUsageRead(true);
    const sf = await get("/api/sessions");
    const of = await get("/api/overview");
    await o.failUsageRead(false);
    check("讀用量失敗：/api/sessions 仍 200、usage=null、sessions 照常",
      sf.status === 200 && sf.data.usage === null && Array.isArray(sf.data.sessions) && sf.data.sessions.some((x) => x.sid === sOk), JSON.stringify(sf.data && sf.data.usage));
    check("讀用量失敗：/api/overview 仍 200、usage=null", of.status === 200 && of.data.usage === null && Array.isArray(of.data.sessions));
  } finally {
    await mf.dispose();
  }
}

// ---------- 主程式 ----------
async function serve() {
  const persist = process.env.OFFICE_TEST_PERSIST ? resolve(process.env.OFFICE_TEST_PERSIST) : mkdtempSync(join(tmpdir(), "office-worker-"));
  if (!process.env.OFFICE_TEST_PERSIST) tempDirs.push(persist);
  const extra = process.env.OFFICE_TEST_RETENTION_DAYS ? { RETENTION_DAYS: process.env.OFFICE_TEST_RETENTION_DAYS } : {};
  await startWorker(persist, extra);
  console.log("\n本機 Worker 已就緒（只供本機測試，非正式環境）");
  console.log(`  URL           ${BASE}`);
  console.log(`  PORT          ${PORT}`);
  console.log(`  INGEST_TOKEN  ${INGEST}${process.env.OFFICE_TEST_INGEST_TOKEN ? "（來自 OFFICE_TEST_INGEST_TOKEN）" : "（隨機）"}`);
  console.log(`  VIEW_TOKEN    ${VIEW}${process.env.OFFICE_TEST_VIEW_TOKEN ? "（來自 OFFICE_TEST_VIEW_TOKEN）" : "（隨機）"}`);
  console.log(`  登入          ${BASE}/?k=${encodeURIComponent(VIEW)}   或 cookie office_k=<VIEW_TOKEN>`);
  console.log(`  資料夾        ${persist}${process.env.OFFICE_TEST_PERSIST ? "（沿用，結束時不刪）" : "（暫存，結束時刪除）"}`);
  console.log("  Ctrl+C 結束\n");
  await new Promise((r) => child.once("exit", r));
  console.log("wrangler dev 已結束");
}

function freshDir() {
  const d = mkdtempSync(join(tmpdir(), "office-worker-"));
  tempDirs.push(d);
  return d;
}

async function runTests() {
  testLimitsUnit();
  const persist = freshDir();
  const ctx = {};
  console.log(`啟動 wrangler dev --local（port ${PORT}，暫存資料夾 ${persist}）`);
  await startWorker(persist);
  await testIngestValidation();
  await testShapes();
  await testPaging();
  await testCspAndAuth();
  await testTsRange();
  await testOverviewIncremental();
  await retentionPhase1(ctx);
  await testOverviewSizeCap(); // 會讓一個對話排第一，放在其他依賴 overview 排序的測試之後
  await stopWorker();
  console.log("停機，直接改 SQLite 把保留測試的事件往回改 30 天");
  await shiftOldEvents(persist, ctx);
  console.log("以 RETENTION_DAYS=\"30d\"、DAILY_MAX_EVENTS=\"-1\"、DAILY_MAX_BYTES=\"1.5\" 重新啟動（同一個資料夾）");
  await startWorker(persist, { RETENTION_DAYS: "30d", DAILY_MAX_EVENTS: "-1", DAILY_MAX_BYTES: "1.5" });
  await retentionPhaseInvalid(ctx);
  await stopWorker();
  console.log("以 RETENTION_DAYS=1 重新啟動（同一個資料夾）");
  await startWorker(persist, { RETENTION_DAYS: "1" });
  await retentionPhase2(ctx);
  await stopWorker();
  console.log("以 DAILY_MAX_EVENTS=5、DAILY_MAX_BYTES=abc 啟動（新的資料夾）");
  await startWorker(freshDir(), { DAILY_MAX_EVENTS: "5", DAILY_MAX_BYTES: "abc" });
  await testDailyEvents();
  await stopWorker();
  console.log("以 DAILY_MAX_BYTES=1000、DAILY_MAX_EVENTS=0 啟動（新的資料夾）");
  await startWorker(freshDir(), { DAILY_MAX_BYTES: "1000", DAILY_MAX_EVENTS: "0" });
  await testDailyBytes();
  await stopWorker();
  await testDirectDO();
}

try {
  if (SERVE) await serve();
  else await runTests();
} catch (e) {
  fail++;
  failures.push(`例外：${e.message.split("\n")[0]}`);
  console.error("\n執行時發生錯誤：", e.stack || e);
} finally {
  await stopWorker().catch(() => {});
  cleanupSync();
}
if (!SERVE) {
  console.log(`\n摘要：${pass} 通過，${fail} 失敗`);
  if (failures.length) console.log("失敗項目：\n  - " + failures.join("\n  - "));
}
process.exit(fail ? 1 : 0);

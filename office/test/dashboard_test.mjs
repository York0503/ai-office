// 監控畫面端對端測試（Playwright + Chromium）
//
// 對 stub 跑（不需要 wrangler）：
//   DASHBOARD_STUB=1 node office/test/dashboard_test.mjs
// 對本機 wrangler dev 跑（Worker 要設好 INGEST_TOKEN / VIEW_TOKEN）：
//   BASE_URL=http://127.0.0.1:8787 INGEST_TOKEN=... VIEW_TOKEN=... node office/test/dashboard_test.mjs
// 其他：
//   INTEROP_REFERENCE=1  Python 端改用 interop_gen.py 的參考實作（office_config 還沒好時才用）
//   SHOT_DIR=/path       截圖存放位置（預設不存）
//
// 測試流程（e2e v2，非對稱）：用 Python（office_config.e2e_encrypt）以公鑰加密假事件 → POST /ingest → 開畫面貼私鑰：
// 沒私鑰提示、格式錯誤、貼到公鑰的提示、私鑰內容不一致、錯誤私鑰顯示「金鑰錯誤」、多把私鑰（第二把才對）、
// 輪換前的舊私鑰（C 對話用舊私鑰對應的公鑰加密）、指紋、總覽/對話/派工樹/紀錄、本輪派工人次、XSS、記住這台裝置、清除私鑰、
// 舊版 office_e2e_keys 會被清掉、不支援 X25519 的瀏覽器有清楚提示；
// 並檢查所有 request 的 URL/header/body 都找不到私鑰（整串、body、URL 編碼、d）、沒有對外網域的請求、沒有 CSP 違規。
// 另外測：agent_id 為 __proto__/constructor/toString、SubagentStop 沒帶 agent_type（回頭更正）、Claude Code 內部 agent 隱藏、
// 總覽增量抓取（after/reset/skipped，替身才測得到的部分在對真 Worker 時略過）、保留天數、translate="no"、DispatchBlocked 已清掉。
// v0.7.0 最後一輪修正：
//   解密快取要比對 sid/ts/id/blob（同 id/blob 搬到別的 sid、或改 ts，要重新驗證、算進「無法解密」；替身才能做）；
//   壞事件（tool_name 數字、agent_id 數字、agent_type 物件、hook_event_name 陣列、null、tool_input 陣列…）不能讓整頁壞掉，
//   處理出錯的那筆標成「無法顯示」並計數，其他事件照常（總覽、對話頁）；私鑰匯入失敗也清空輸入框；
//   「有 N 筆紀錄無法解密」在對話頁只算這個對話（G 對話 1 筆、H 對話 3 筆：用正確公鑰加密後改 ts 灌進去，兩邊都測得到）；
//   免費方案容量列（usage）：沒有 usage 不顯示、正常、80% 黃、字元數比例較高時以字元數為準、滿了紅、last_limited_ts 紅、
//   最近 30 分鐘內 last_write_error_ts 紅、超過 30 分鐘恢復正常、usage=null 不顯示（替身才能控制；對真 Worker 只驗目前狀態）。
import { randomBytes } from "node:crypto";
import { mkdirSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { createRequire } from "node:module";
import { execSync } from "node:child_process";
import { pyGen, nodeKeyPair, keyStrings } from "./interop_test.mjs";
import { startStub } from "./dashboard_stub_server.mjs";

function loadPlaywright() {
  const req = createRequire(import.meta.url);
  try { return req("playwright"); } catch { /* 全域安裝 */ }
  const root = execSync("npm root -g", { encoding: "utf8" }).trim();
  return createRequire(path.join(root, "noop.js"))("playwright");
}

const results = [];
function check(name, ok, detail = "") {
  results.push({ name, ok: !!ok });
  console.log(`${ok ? "PASS" : "FAIL"}  ${name}${!ok && detail ? "  — " + detail : ""}`);
}

const P1 = "第一輪：先暖身 🙂";
const P2 = "請幫我加上端對端加密 🔐 並更新監控畫面";
const XSS_PROMPT = 'XSS 測試 <img src="/xss-probe-1.png" onerror="window.__xss=1"><script>window.__xss=2</script>';

function fakeSessions(now) {
  let t = now - 7 * 60000; // Worker 拒收和伺服器時間差超過 10 分鐘的 ts，全部放在 7 分鐘內
  const A = [], B = [], C = [];
  const a = obj => { t += 1000; A.push({ session_id: "e2e-test-session-A", ts: t, obj }); };
  a({ hook_event_name: "SessionStart", cwd: "/home/demo/加密專案", client: "cli", source: "claude" });
  a({ hook_event_name: "UserPromptSubmit", prompt: P1 });
  a({ hook_event_name: "PreToolUse", tool_name: "Agent", tool_input: { subagent_type: "product-director", description: "釐清需求", prompt: "釐清需求" } });
  a({ hook_event_name: "SubagentStart", agent_id: "agpd1", agent_type: "product-director" });
  a({ hook_event_name: "SubagentStop", agent_id: "agpd1", agent_type: "product-director", last_assistant_message: "需求清楚了" });
  a({ hook_event_name: "UserPromptSubmit", prompt: P2 });
  a({ hook_event_name: "Thinking", text: "THINK-MARKER 先想清楚金鑰怎麼派生" });
  a({ hook_event_name: "PreToolUse", tool_name: "Agent", tool_input: { subagent_type: "cto", description: "規劃 E2E 加密", prompt: "規劃 E2E 加密" } });
  a({ hook_event_name: "SubagentStart", agent_id: "agcto1", agent_type: "ai-office:cto" });
  a({ hook_event_name: "PreToolUse", agent_id: "agcto1", agent_type: "ai-office:cto", tool_name: "Agent", tool_input: { subagent_type: "ai-office:frontend-lead", description: "改監控畫面", prompt: "改監控畫面" } });
  a({ hook_event_name: "SubagentStart", agent_id: "agfe1", agent_type: "frontend-lead" });
  a({ hook_event_name: "PreToolUse", agent_id: "agfe1", agent_type: "frontend-lead", tool_name: "Bash", tool_input: { command: "echo BASH-MARKER-e2e" } });
  a({ hook_event_name: "PostToolUse", agent_id: "agfe1", agent_type: "frontend-lead", tool_name: "Bash", tool_input: { command: "echo BASH-MARKER-e2e" } });
  a({ hook_event_name: "SubagentStop", agent_id: "agfe1", agent_type: "frontend-lead", last_assistant_message: "畫面改好了" });
  a({ hook_event_name: "SubagentStop", agent_id: "agcto1", agent_type: "ai-office:cto", last_assistant_message: "研發完成" });
  a({ hook_event_name: "UserPromptSubmit", prompt: "<task-notification>cto done</task-notification>" }); // 系統訊息：不開新的一輪
  a({ hook_event_name: "PreToolUse", tool_name: "Agent", tool_input: { subagent_type: "qa-manager", description: "品保檢查", prompt: "品保檢查" } });
  a({ hook_event_name: "SubagentStart", agent_id: "agqa1", agent_type: "qa-manager" });
  a({ hook_event_name: "PreToolUse", agent_id: "agqa1", agent_type: "qa-manager", tool_name: "Read", tool_input: { file_path: "/repo/office/src/dashboard.html" } });

  t = now - 6 * 60000;
  const b = obj => { t += 1000; B.push({ session_id: "e2e-test-session-B-xss", ts: t, obj }); };
  b({ hook_event_name: "UserPromptSubmit", prompt: XSS_PROMPT, cwd: '/tmp/"><img src=/xss-probe-3.png>' });
  b({ hook_event_name: "PreToolUse", tool_name: "Bash", agent_type: "__proto__", tool_input: { command: "<img src=/xss-probe-2.png onerror=window.__xss=3>" } });

  t = now - 5.5 * 60000;
  const c = obj => { t += 1000; C.push({ session_id: "e2e-test-session-C-oldkey", ts: t, obj }); };
  c({ hook_event_name: "UserPromptSubmit", prompt: "OLDKEY-MARKER 用輪換前的舊金鑰加密的對話" });
  c({ hook_event_name: "PreToolUse", tool_name: "WebSearch", tool_input: { query: "中文 query 🔍" } });

  // D：agent_id 是物件原型上的名字（解密後資料不可信）
  t = now - 5 * 60000;
  const D = [], d = obj => { t += 1000; D.push({ session_id: "e2e-test-session-D-proto", ts: t, obj }); };
  d({ hook_event_name: "UserPromptSubmit", prompt: "SPECIAL-ID 特殊 agent_id 測試" });
  d({ hook_event_name: "PreToolUse", tool_name: "Agent", tool_input: { subagent_type: "reviewer", description: "審查", prompt: "審查" } });
  d({ hook_event_name: "SubagentStart", agent_id: "__proto__", agent_type: "reviewer" });
  d({ hook_event_name: "PreToolUse", agent_id: "__proto__", agent_type: "reviewer", tool_name: "Read", tool_input: { file_path: "/repo/proto.txt" } });
  d({ hook_event_name: "Thinking", agent_id: "__proto__", text: "PROTO-THINK" });
  d({ hook_event_name: "PreToolUse", tool_name: "Agent", tool_input: { subagent_type: "red-team", description: "找盲點", prompt: "找盲點" } });
  d({ hook_event_name: "SubagentStart", agent_id: "constructor", agent_type: "red-team" });
  d({ hook_event_name: "PreToolUse", agent_id: "constructor", agent_type: "red-team", tool_name: "Bash", tool_input: { command: "echo CTOR-MARKER" } });
  d({ hook_event_name: "PreToolUse", tool_name: "Agent", tool_input: { subagent_type: "test-engineer", description: "測試", prompt: "測試" } });
  d({ hook_event_name: "SubagentStart", agent_id: "toString", agent_type: "test-engineer" });
  d({ hook_event_name: "PreToolUse", agent_id: "toString", agent_type: "test-engineer", tool_name: "Bash", tool_input: { command: "echo TOSTRING-MARKER" } });
  d({ hook_event_name: "SubagentStop", agent_id: "__proto__", agent_type: "reviewer", last_assistant_message: "PROTO-DONE" });
  d({ hook_event_name: "constructor", agent_id: "toString" }); // 事件名稱也是原型上的名字

  // E：SubagentStop 沒帶 agent_type（Claude Code 內部 agent 會送 agent_type=""）、或比 SubagentStart 先到
  t = now - 4 * 60000;
  const E = [], e = obj => { t += 1000; E.push({ session_id: "e2e-test-session-E-unknown", ts: t, obj }); };
  e({ hook_event_name: "UserPromptSubmit", prompt: "UNKNOWN-TYPE 測試" });
  e({ hook_event_name: "PreToolUse", tool_name: "Agent", tool_input: { subagent_type: "data-analyst", description: "算數字", prompt: "算數字" } });
  e({ hook_event_name: "SubagentStop", agent_id: "agE1", last_assistant_message: "E1-REPORT" }); // 比 SubagentStart 先到、沒帶類型
  e({ hook_event_name: "SubagentStart", agent_id: "agE1", agent_type: "data-analyst" });
  e({ hook_event_name: "PreToolUse", tool_name: "Agent", tool_input: { subagent_type: "tech-writer", description: "寫文件", prompt: "寫文件" } });
  e({ hook_event_name: "SubagentStart", agent_id: "agE2" }); // 沒帶類型：用派工時的 subagent_type
  e({ hook_event_name: "PreToolUse", agent_id: "agE2", tool_name: "Write", tool_input: { file_path: "/repo/E2-DOC.md" } });
  // agE3：Claude Code 內部 agent（提示建議、/btw）：沒有 SubagentStart、agent_type 是空字串、哪裡都查不到類型 → 要隱藏
  e({ hook_event_name: "PreToolUse", agent_id: "agE3", agent_type: "", tool_name: "Read", tool_input: { file_path: "/repo/E3-TOOL.md" } });
  e({ hook_event_name: "SubagentStop", agent_id: "agE3", agent_type: "", last_assistant_message: "E3-INTERNAL" });
  e({ hook_event_name: "SubagentStop", agent_id: "agE4", agent_type: "", last_assistant_message: "E4-REPORT" }); // 之後才知道類型：先隱藏，知道後照常顯示
  e({ hook_event_name: "SubagentStart", agent_id: "agE5" }); // 有 SubagentStart 但沒帶類型、也沒有派工可配對 → 顯示「未知 agent」
  e({ hook_event_name: "PreToolUse", agent_id: "agE5", tool_name: "Read", tool_input: { file_path: "/repo/E5-NOTYPE.md" } });
  [E[2].ts, E[3].ts] = [E[3].ts, E[2].ts]; // 實際時間 Start 在前，但 Stop 先進資料庫（id 比較小）

  // F：增量抓取的 reset / skipped（只有替身能控制，真的 Worker 只灌資料）
  t = now - 3 * 60000;
  const F = [], f = obj => { t += 1000; F.push({ session_id: "e2e-test-session-F-incr", ts: t, obj }); };
  f({ hook_event_name: "UserPromptSubmit", prompt: "INCR-F 增量測試" });
  f({ hook_event_name: "PreToolUse", tool_name: "Read", tool_input: { file_path: "/repo/f1.txt" } });

  // G / H：之後各灌幾筆改過 ts 的密文（G 1 筆、H 3 筆），測對話頁「無法解密」只算這個對話
  t = now - 2.5 * 60000;
  const G = [], g = obj => { t += 1000; G.push({ session_id: "e2e-test-session-G-undec", ts: t, obj }); };
  g({ hook_event_name: "UserPromptSubmit", prompt: "UNDEC-G 對話 G" });
  g({ hook_event_name: "PreToolUse", tool_name: "Bash", tool_input: { command: "echo G-GOOD-1" } });
  const H = [], h = obj => { t += 1000; H.push({ session_id: "e2e-test-session-H-undec", ts: t, obj }); };
  h({ hook_event_name: "UserPromptSubmit", prompt: "UNDEC-H 對話 H" });
  h({ hook_event_name: "PreToolUse", tool_name: "Bash", tool_input: { command: "echo H-GOOD-1" } });

  // K：欄位型別不對的壞事件（解密後資料不可信），不能讓整頁壞掉
  t = now - 2 * 60000;
  const K = [], kk = obj => { t += 1000; K.push({ session_id: "e2e-test-session-K-badfields", ts: t, obj }); };
  kk({ hook_event_name: "UserPromptSubmit", prompt: "BADEV-MARKER 壞事件測試" });
  kk({ hook_event_name: "PreToolUse", tool_name: 42, tool_input: { command: "echo K-NUMTOOL" } });
  kk({ hook_event_name: "PreToolUse", agent_id: 7, agent_type: "reviewer", tool_name: "Read", tool_input: { file_path: "/repo/K-NUMID.md" } });
  kk({ hook_event_name: "SubagentStart", agent_id: "agK1", agent_type: { evil: 1 } });
  kk({ hook_event_name: ["PreToolUse"], agent_id: "agK1", tool_name: "Read" });
  kk({ hook_event_name: "PreToolUse", tool_name: null, agent_id: null, agent_type: null, tool_input: [1, 2] });
  kk({ hook_event_name: "PreToolUse", tool_name: ["Bash"], agent_type: 5, tool_input: "not-an-object" });
  kk({ hook_event_name: "Thinking", text: { a: 1 } });
  kk({ hook_event_name: { x: 1 }, prompt: 123 });
  kk({ hook_event_name: "PreToolUse", tool_name: "Bash", tool_input: { command: { toString: 1 } } }); // String() 會丟錯 → 這筆「無法顯示」
  kk({ hook_event_name: "PreToolUse", tool_name: "Bash", tool_input: { command: "echo K-AFTER-MARKER" } });
  return { A, B, C, D, E, F, G, H, K };
}

// 私鑰在網路請求裡可能出現的樣子：整串、body、URL 編碼（含前後空白版本）、d 的 hex / base64 / base64url
function keyForms(k) {
  const body = k.privkey.slice(8), std = k.d.toString("base64");
  return [k.privkey, body, encodeURIComponent(k.privkey), encodeURIComponent(" \n" + k.privkey), encodeURIComponent(body),
    k.d.toString("hex"), std, std.replace(/=+$/, ""), encodeURIComponent(std), k.d.toString("base64url")];
}

async function ingest(base, token, events) {
  for (let i = 0; i < events.length; i += 50) {
    const res = await fetch(base + "/ingest", { method: "POST", headers: { authorization: `Bearer ${token}`, "content-type": "application/json" }, body: JSON.stringify({ events: events.slice(i, i + 50) }) });
    if (!res.ok) throw new Error(`ingest 失敗：HTTP ${res.status} ${await res.text()}`);
  }
}

async function main() {
  let stub = null, BASE = process.env.BASE_URL || "http://127.0.0.1:8787";
  let INGEST = process.env.INGEST_TOKEN, VIEW = process.env.VIEW_TOKEN;
  if (process.env.DASHBOARD_STUB === "1") {
    INGEST = randomBytes(16).toString("hex"); VIEW = randomBytes(16).toString("hex");
    stub = await startStub({ ingestToken: INGEST, viewToken: VIEW });
    BASE = stub.url;
  }
  if (!INGEST || !VIEW) throw new Error("請設定 INGEST_TOKEN 和 VIEW_TOKEN（或用 DASHBOARD_STUB=1 跑替身）");
  BASE = BASE.replace(/\/+$/, "");
  const baseOrigin = new URL(BASE).origin;
  const SHOT_DIR = process.env.SHOT_DIR || "";
  if (SHOT_DIR) mkdirSync(SHOT_DIR, { recursive: true });
  console.log(`目標：${stub ? "stub " : ""}${BASE}`);

  // 主要那組鑰匙用 Python genkeys 產生（正式模式 = office_config.e2e_generate_keypair）；錯誤私鑰、舊私鑰用 Node 產生
  const gk = pyGen("genkeys", {});
  const gkRaw = Buffer.from(gk.privkey.slice(8), "base64url");
  const key = keyStrings(gkRaw.subarray(0, 32), gkRaw.subarray(32, 64));
  if (key.pubkey !== gk.pubkey || key.fp !== gk.fp) throw new Error("genkeys 的公鑰/指紋和私鑰對不起來");
  const wrong = nodeKeyPair(), oldKey = nodeKeyPair(), other = nodeKeyPair();
  const mismatchPriv = "AIO-SK1-" + Buffer.concat([key.d, other.pub]).toString("base64url"); // d 和 pub 不是同一組
  const { A, B, C, D, E, F, G, H, K } = fakeSessions(Date.now());
  const plainA = A.concat(B, D, E, F, G, H, K);
  const encA = pyGen("encrypt", { pubkey: key.pubkey, events: plainA });
  const encC = pyGen("encrypt", { pubkey: oldKey.pubkey, events: C });
  console.log(`Python 端：${encA.reference ? "參考實作（非 office_config）" : "office_config（正式）"}；A/B/D/E/F 用目前的公鑰、C 用舊私鑰對應的公鑰加密（測多把私鑰輪換）`);
  await ingest(BASE, INGEST, encA.events.concat(encC.events));
  check("POST /ingest 灌入密文", true);
  const sidA = encA.events[0].sid, sidB = encA.events[A.length].sid, sidC = encC.events[0].sid;
  const sidOf = name => encA.events[plainA.findIndex(x => x.session_id === name)].sid;
  const sidD = sidOf("e2e-test-session-D-proto"), sidE = sidOf("e2e-test-session-E-unknown"), sidF = sidOf("e2e-test-session-F-incr");
  const sidG = sidOf("e2e-test-session-G-undec"), sidH = sidOf("e2e-test-session-H-undec"), sidK = sidOf("e2e-test-session-K-badfields");
  const encOf = (name, i) => encA.events[plainA.findIndex(x => x.session_id === name) + i];
  // 測試中途再灌新事件（用正確金鑰加密）
  const addEvents = async (session_id, objs) => {
    let t = Date.now();
    const evs = pyGen("encrypt", { pubkey: key.pubkey, events: objs.map(obj => ({ session_id, ts: ++t, obj })) });
    await ingest(BASE, INGEST, evs.events);
  };

  const { chromium } = loadPlaywright();
  const browser = await chromium.launch();
  const requests = [], consoleErrs = [], pageErrs = [];
  try {
    const ctx = await browser.newContext({ locale: "zh-TW", viewport: { width: 1280, height: 900 } });
    await ctx.addInitScript(() => {
      document.addEventListener("securitypolicyviolation", e => console.error(`CSPV ${e.violatedDirective} ${e.blockedURI}`));
    });
    const ovResp = []; // 每次 /api/overview 的 { url, body }
    ctx.on("response", r => { if (r.url().includes("/api/overview")) ovResp.push((async () => ({ url: r.url(), body: await r.json().catch(() => null) }))()); });
    const ovUrls = [];
    ctx.on("request", req => { if (req.url().includes("/api/overview")) ovUrls.push(req.url()); });
    ctx.on("request", req => { requests.push((async () => ({ url: req.url(), headers: await req.allHeaders().catch(() => req.headers()), body: req.postData() || "" }))()); });
    const watch = page => {
      page.on("console", m => { if (m.type() === "error") consoleErrs.push(m.text()); });
      page.on("pageerror", e => pageErrs.push(String(e)));
    };
    ctx.on("page", watch);
    const page = await ctx.newPage();
    const shot = async name => { if (SHOT_DIR) await page.screenshot({ path: path.join(SHOT_DIR, name), fullPage: false }); };
    const T = 15000;

    const resp = await page.goto(BASE + "/?k=" + encodeURIComponent(VIEW));
    check("打開監控畫面（VIEW_TOKEN 登入）", resp && resp.ok(), resp && String(resp.status()));
    const cspHeader = (await resp.allHeaders())["content-security-policy"] || "";
    check("回應有 CSP header 且 script-src 只允許 nonce", /script-src 'nonce-[^']+'/.test(cspHeader) && /default-src 'none'/.test(cspHeader), cspHeader);
    check("頁面裡沒有殘留 __CSP_NONCE__", !(await page.content()).includes("__CSP_NONCE__"));

    // 1. 沒有私鑰
    await page.locator("#keyNotice", { hasText: "請先輸入解密私鑰" }).waitFor({ timeout: T });
    check("沒私鑰時提示要輸入私鑰、私鑰面板自動打開", await page.locator("#keyPanel").isVisible());
    check("私鑰輸入框是 type=password", (await page.getAttribute("#keyInput", "type")) === "password");
    check("面板用「私鑰」說法", (await page.textContent("#keyTitle")).includes("私鑰") && (await page.getAttribute("#keyInput", "placeholder")).startsWith("AIO-SK1-"));
    await shot("1-need-key.png");

    // 2. 格式錯誤、貼到公鑰、全形空白包住、私鑰內容不一致
    const addAndMsg = async (text, want) => {
      await page.fill("#keyInput", text);
      await page.click("#keyAdd");
      await page.locator("#keyMsg", { hasText: want }).waitFor({ timeout: T });
      return (await page.locator("#keyList li").count()) === 0 && (await page.inputValue("#keyInput")) === "";
    };
    check("格式錯誤的私鑰顯示「私鑰格式錯誤」、輸入框清空", await addAndMsg("abc123", "私鑰格式錯誤"));
    check("貼到 AIO-PK1- 公鑰時提示「這是公鑰，請貼私鑰」", await addAndMsg(key.pubkey, "這是公鑰，請貼私鑰"));
    check("前後是 U+3000 全形空白的私鑰視為格式錯誤", await addAndMsg("\u3000" + key.privkey + "\u3000", "私鑰格式錯誤"));
    check("私鑰內的 pub 與 d 不符（匯入失敗）時顯示「金鑰錯誤」、不加入、輸入框清空", await addAndMsg(mismatchPriv, "金鑰錯誤"));

    // 3. 錯誤私鑰（格式對、但不是這組）
    await page.fill("#keyInput", wrong.privkey);
    await page.click("#keyAdd");
    await page.locator("#keyNotice", { hasText: "金鑰錯誤" }).waitFor({ timeout: T });
    check("錯誤私鑰顯示「金鑰錯誤」", true);
    check("錯誤私鑰時頁面沒有壞掉（總覽卡片標示解不開）", await page.locator("#overview .card", { hasText: "金鑰錯誤" }).first().isVisible());
    check("加入私鑰後輸入框清空", (await page.inputValue("#keyInput")) === "");
    await shot("2-wrong-key.png");

    // 4. 再加正確私鑰（前後帶 ASCII 空白和換行，要能接受）：第一把錯、第二把對
    await page.fill("#keyInput", " \n" + key.privkey + "\t ");
    await page.click("#keyAdd");
    const cardA = page.locator(`#overview .card[data-session="${sidA}"]`);
    await cardA.locator("b", { hasText: P2 }).waitFor({ timeout: T });
    check("兩把私鑰（第二把才對）能解開，總覽顯示最新一輪指令", true);
    const listTxt = await page.textContent("#keyList");
    check(`私鑰清單顯示指紋（= Python e2e_fingerprint ${gk.fp}）`, listTxt.includes("指紋 " + gk.fp) && listTxt.includes("指紋 " + wrong.fp)
      && (await page.locator(`#keyList li[data-fp="${gk.fp}"]`, { hasText: "解得開" }).count()) === 1, listTxt);
    check("總覽卡片顯示本輪派工 3 人次", (await cardA.locator("[data-round-dispatch]").getAttribute("data-round-dispatch")) === "3",
      await cardA.locator("[data-round-dispatch]").textContent());
    check("用舊公鑰加密的對話標示解不開", await page.locator(`#overview .card[data-session="${sidC}"]`, { hasText: "金鑰錯誤" }).isVisible());
    check("部分解不開時顯示「無法解密」筆數提示", /無法解密/.test(await page.textContent("#keyNotice")));
    await shot("3-overview-partial.png");

    // 5. 加入輪換前的舊私鑰
    await page.fill("#keyInput", oldKey.privkey);
    await page.click("#keyAdd");
    await page.locator(`#overview .card[data-session="${sidC}"] b`, { hasText: "OLDKEY-MARKER" }).waitFor({ timeout: T });
    check("加入舊私鑰後，舊對話也解得開（多把私鑰輪換）", true);
    await page.waitForFunction(() => document.getElementById("keyNotice").hidden, null, { timeout: T });
    check("全部解得開時金鑰警告消失", true);
    check("私鑰清單有 3 把", (await page.locator("#keyList li").count()) === 3);
    await page.fill("#keyInput", key.privkey);
    await page.click("#keyAdd");
    await page.locator("#keyMsg", { hasText: "已經加過" }).waitFor({ timeout: T });
    check("同一把私鑰再貼一次不會重複加入", (await page.locator("#keyList li").count()) === 3);
    const remTxt = await page.textContent('label:has(#keyRemember)');
    check("「記住這台裝置」說明：勾了存 localStorage、不勾也暫存在 sessionStorage 直到關掉分頁", /localStorage/.test(remTxt) && /sessionStorage/.test(remTxt) && /關掉這個分頁/.test(remTxt) && !/不勾只存/.test(remTxt), remTxt);
    await page.click("#keyClose");
    await shot("4-overview.png");

    // ---- v0.7.0 最後一輪修正 ----
    // 免費方案容量列
    const usageState = () => page.evaluate(() => { const el = document.getElementById("usage"); return { hidden: el.hidden, level: el.dataset.level || "", text: el.textContent, html: el.innerHTML }; });
    const waitUsage = async (fn, label) => {
      const t0 = Date.now(); let st;
      while (Date.now() - t0 < T) { st = await usageState(); if (fn(st)) return [true, st]; await page.waitForTimeout(250); }
      return [false, st || await usageState()];
    };
    const day = new Date().toISOString().slice(0, 10);
    const U = o => Object.assign({ day, events: 0, bytes: 0, max_events: 5000, max_bytes: 10000000, last_limited_ts: null, last_write_error_ts: null }, o);
    if (stub) {
      let r = await waitUsage(s => s.hidden);
      check("沒有 usage 欄位（舊 Worker）：不顯示容量列、總覽照常", r[0] && await cardA.isVisible(), JSON.stringify(r[1]));
      stub.setUsage(U({ events: 1234, bytes: 1000, day: '<img src="/xss-probe-4.png">' }));
      r = await waitUsage(s => !s.hidden && s.level === "ok");
      check("容量正常：顯示「今天已用 1,234 / 上限 5,000 筆」", r[0] && r[1].text.includes("今天已用 1,234 / 上限 5,000 筆") && !/<img/.test(r[1].html), JSON.stringify(r[1]));
      stub.setUsage(U({ events: 4250, bytes: 1000 }));
      r = await waitUsage(s => s.level === "warn");
      check("容量 85%：黃色提醒「今天容量已用 85%，快滿了」", r[0] && r[1].text.includes("今天容量已用 85%，快滿了"), JSON.stringify(r[1]));
      stub.setUsage(U({ events: 10, bytes: 9000000 }));
      r = await waitUsage(s => s.level === "warn" && s.text.includes("90%"));
      check("筆數少但字元數 90%：以比例較高的字元數判斷（黃色 90%）", r[0], JSON.stringify(r[1]));
      stub.setUsage(U({ events: 5000, bytes: 1000 }));
      r = await waitUsage(s => s.level === "full");
      check("容量滿了：紅色「今天容量已滿，新紀錄暫停記錄，agent 可能仍在工作」", r[0] && r[1].text.includes("今天容量已滿，新紀錄暫停記錄，agent 可能仍在工作") && r[1].text.includes("5,000 / 5,000"), JSON.stringify(r[1]));
      stub.setUsage(U({ events: 10, bytes: 100, last_limited_ts: Date.now() - 60000 }));
      r = await waitUsage(s => s.level === "full" && s.text.includes("超過上限"));
      check("今天有 429（last_limited_ts）：即使筆數少也顯示紅色已滿", r[0] && r[1].text.includes("今天容量已滿"), JSON.stringify(r[1]));
      stub.setUsage(U({ events: 10, bytes: 100, last_write_error_ts: Date.now() - 5 * 60000 }));
      r = await waitUsage(s => s.level === "full" && s.text.includes("寫入失敗") && !s.text.includes("超過上限"));
      check("最近 30 分鐘內寫入失敗：紅色已滿，附「寫入失敗（可能是 Cloudflare 免費方案額度或儲存已滿）」", r[0] && r[1].text.includes("寫入失敗（可能是 Cloudflare 免費方案額度或儲存已滿）"), JSON.stringify(r[1]));
      stub.setUsage(U({ events: 10, bytes: 100, last_write_error_ts: Date.now() - 40 * 60000 }));
      r = await waitUsage(s => s.level === "ok");
      check("寫入失敗已超過 30 分鐘：回到正常", r[0] && !r[1].text.includes("寫入失敗"), JSON.stringify(r[1]));
      stub.setUsage(null);
      r = await waitUsage(s => s.hidden);
      check("usage = null：不顯示容量列、總覽照常", r[0] && await cardA.isVisible(), JSON.stringify(r[1]));
      stub.setUsage(U({ events: 100, bytes: 1000 }));
    } else {
      const apiUsage = await page.evaluate(async () => { const r = await fetch("/api/overview?hours=24&per=1", { credentials: "same-origin" }); const b = await r.json(); return "usage" in b ? b.usage : "__missing__"; });
      if (apiUsage && apiUsage !== "__missing__" && typeof apiUsage === "object") {
        const r = await waitUsage(s => !s.hidden && s.level !== "");
        check("真 Worker 有回 usage：顯示容量列且是正常狀態", r[0] && r[1].level === "ok" && /今天已用 [\d,]+ \/ 上限 [\d,]+ 筆/.test(r[1].text), JSON.stringify({ apiUsage, st: r[1] }));
      } else {
        const r = await waitUsage(s => s.hidden);
        check("真 Worker 沒回 usage（還沒實作）：不顯示容量列、頁面照常", r[0] && await cardA.isVisible(), JSON.stringify(r[1]));
        console.log("NOTE  這個 Worker 的 /api/overview 沒有 usage 欄位，容量列正常狀態的檢查略過");
      }
    }

    // 壞事件（K 對話）：總覽照常
    const cardK = page.locator(`#overview .card[data-session="${sidK}"]`);
    await cardK.locator("b", { hasText: "BADEV-MARKER" }).waitFor({ timeout: T });
    await cardK.locator(".who", { hasText: "K-AFTER-MARKER" }).waitFor({ timeout: T });
    check("欄位型別不對的壞事件不會讓總覽壞掉（K 卡片顯示標題和後面的事件，其他卡片照常）", await cardA.isVisible() && await page.locator(`#overview .card[data-session="${sidD}"]`).isVisible());

    // 「無法解密」筆數依頁面：G 灌 1 筆、H 灌 3 筆改過 ts 的密文（AAD 對不上）
    const tamper = (name, i, dts) => { const e = encOf(name, i); return { sid: e.sid, ts: e.ts + dts, blob: e.blob }; };
    await ingest(BASE, INGEST, [tamper("e2e-test-session-G-undec", 1, 7),
      tamper("e2e-test-session-H-undec", 1, 7), tamper("e2e-test-session-H-undec", 1, 8), tamper("e2e-test-session-H-undec", 0, 9)]);
    const cardG = page.locator(`#overview .card[data-session="${sidG}"]`), cardH = page.locator(`#overview .card[data-session="${sidH}"]`);
    await cardG.locator(".more", { hasText: "1 筆無法解密" }).waitFor({ timeout: T });
    await cardH.locator(".more", { hasText: "3 筆無法解密" }).waitFor({ timeout: T });
    const undecOf = () => page.evaluate(() => { const n = document.getElementById("keyNotice"); return n.hidden ? null : n.dataset.undec || null; });
    const waitUndec = async want => { const t0 = Date.now(); let v; while (Date.now() - t0 < T) { v = await undecOf(); if (v === want) return [true, v]; await page.waitForTimeout(200); } return [false, v]; };
    let u = await waitUndec("4");
    check("改過 ts 的密文算「無法解密」（總覽：G 1 筆 + H 3 筆 = 4 筆）", u[0], String(u[1]));
    await cardG.click();
    await page.click("#tab-log");
    await page.locator("#log", { hasText: "G-GOOD-1" }).waitFor({ timeout: T });
    u = await waitUndec("1");
    check("對話頁的「有 N 筆紀錄無法解密」只算這個對話（G = 1）", u[0] && /有 1 筆紀錄無法解密/.test(await page.textContent("#keyNotice")), String(u[1]));
    await page.selectOption("#sessionSel", sidH);
    await page.locator("#log", { hasText: "H-GOOD-1" }).waitFor({ timeout: T });
    u = await waitUndec("3");
    check("換到 H 對話：只算 H 的 3 筆", u[0], String(u[1]));
    check("H 對話紀錄頁有 3 筆標示「無法解密」", (await page.locator("#log details.ev.undec").count()) === 3, String(await page.locator("#log details.ev.undec").count()));

    if (stub) {
      // 解密快取不能繞過 AAD：同 id/blob 換 ts（G 已經解過、在快取裡）
      const gRow = stub.rows.find(r => r.sid === sidG && r.blob === encOf("e2e-test-session-G-undec", 1).blob && r.ts === encOf("e2e-test-session-G-undec", 1).ts);
      gRow.ts += 1;
      await page.selectOption("#sessionSel", sidG);
      u = await waitUndec("2");
      await page.locator("#log", { hasText: "UNDEC-G" }).waitFor({ timeout: T });
      check("同 id/blob 但 ts 被改：不用快取，重新驗證解不開（G 變成 2 筆無法解密、G-GOOD-1 不再顯示）", u[0] && !(await page.textContent("#log")).includes("G-GOOD-1"), String(u[1]));
      // 同 id/blob/ts 搬到別的 sid（A 的第一句指令已經在快取裡）
      const fakeSid = randomBytes(16).toString("hex");
      const aRow = stub.rows.find(r => r.sid === sidA && r.blob === encA.events[1].blob);
      stub.rows.push({ id: aRow.id, ts: aRow.ts, sid: fakeSid, blob: aRow.blob });
      await page.click("#tab-overview");
      const cardFake = page.locator(`#overview .card[data-session="${fakeSid}"]`);
      await cardFake.waitFor({ timeout: T });
      const fakeTxt = await cardFake.textContent();
      check("同 id/blob 搬到別的 sid：不用快取，重新驗證解不開（卡片顯示金鑰錯誤、不出現原本的內容）", fakeTxt.includes("金鑰錯誤") && !fakeTxt.includes(P1.slice(0, 5)), fakeTxt.replace(/\s+/g, " ").slice(0, 200));
    } else {
      console.log("SKIP  解密快取換 sid / 換 ts（要替身才能造同一個 id；對真 Worker 略過）");
      await page.click("#tab-overview");
    }

    // 壞事件（K 對話）：對話頁照常，處理出錯的那筆標成「無法顯示」
    await cardK.click();
    await page.click("#tab-log");
    await page.locator("#log", { hasText: "K-AFTER-MARKER" }).waitFor({ timeout: T });
    const logK = await page.textContent("#log");
    check("壞事件不讓對話頁壞掉：數字 agent_id 的事件、後面的事件都照常顯示", logK.includes("K-NUMID.md") && logK.includes("BADEV-MARKER") && logK.includes("K-AFTER-MARKER"), logK.slice(0, 300));
    check("處理出錯的那筆標成「無法顯示」，上方統計有可見的筆數（1）", (await page.getAttribute("#statBad", "data-n").catch(() => null)) === "1"
      && (await page.locator("#log details.ev", { hasText: "無法顯示" }).count()) === 1);
    await page.click("#tab-office");
    await page.locator("#rooms .tile").first().waitFor({ timeout: T });
    await page.click("#tab-tree");
    await page.locator("#tree button.node").first().waitFor({ timeout: T });
    check("K 對話的辦公室、派工樹頁也正常（數字 agent_id 顯示成審查員）", (await page.textContent("#tree")).includes("審查員"));
    await page.click("#tab-overview");

    // ---- v0.7.0 第 1 輪修正 ----
    // 9 號項：不要被瀏覽器自動翻譯
    check('<html> 有 translate="no"、head 有 <meta name="google" content="notranslate">', await page.evaluate(() =>
      document.documentElement.getAttribute("translate") === "no" && !!document.head.querySelector('meta[name="google"][content="notranslate"]')));
    // 13 號項：dispatch_guard 拿掉後的 DispatchBlocked 程式、字串都清掉
    const html0 = await page.content();
    check("頁面裡沒有 DispatchBlocked / dispatchBlocked / hierarchyBlocked 殘留", !/DispatchBlocked|dispatchBlocked|hierarchyBlocked/.test(html0));

    // 鑰匙格式（完整的共用向量在 interop_test.mjs）：頁面上的 OfficeCrypto 是 v2、舊的對稱 API 已刪掉
    const pk = await page.evaluate(({ priv, pub }) => {
      const OC = window.OfficeCrypto;
      return {
        priv: !!OC.parsePrivKey(priv), privWs: !!OC.parsePrivKey(" \t\n" + priv + "\r\n\v\f"), privNbsp: OC.parsePrivKey("\u00a0" + priv) === null,
        pub: !!OC.parsePubKey(pub), pubAsPriv: OC.parsePrivKey(pub) === null, privAsPub: OC.parsePubKey(priv) === null,
        lower: OC.parsePrivKey(priv.replace("AIO-SK1-", "aio-sk1-")) === null, noLegacy: !("parseKey" in OC) && !("deriveKeys" in OC),
      };
    }, { priv: key.privkey, pub: key.pubkey });
    const pkBad = Object.entries(pk).filter(([, v]) => v !== true).map(([k]) => k);
    check("parsePrivKey / parsePubKey：只去 ASCII 空白、前綴大小寫敏感、公私鑰不混用；沒有舊的 parseKey/deriveKeys", pkBad.length === 0, pkBad.join(","));

    // 4 號項：特殊 agent_id
    const cardD = page.locator(`#overview .card[data-session="${sidD}"]`);
    await cardD.locator("b", { hasText: "SPECIAL-ID" }).waitFor({ timeout: T });
    const cardDTxt = await cardD.textContent();
    check("agent_id 為 constructor / toString 的 agent 在總覽正常顯示（紅隊、測試工程師）", cardDTxt.includes("紅隊") && cardDTxt.includes("測試工程師"), cardDTxt.replace(/\s+/g, " ").slice(0, 300));
    const polluted = () => page.evaluate(() => {
      const o = {};
      return ["status", "timeline", "type", "key", "thoughts", "action", "report", "errors", "parent"].filter(k => k in o || Object.prototype.hasOwnProperty.call(Object.prototype, k));
    });
    check("總覽處理後 Object.prototype 沒有被汙染", (await polluted()).length === 0, (await polluted()).join(","));

    // 8 號項：SubagentStop 沒帶類型；Claude Code 內部 agent（agE3、還不知道類型的 agE4）不算人數
    const cardE = page.locator(`#overview .card[data-session="${sidE}"]`);
    await cardE.locator("b", { hasText: "UNKNOWN-TYPE" }).waitFor({ timeout: T });
    const cardETxt = await cardE.locator(".who").textContent();
    check("總覽卡片不出現 unknown / 外包", !/unknown|外包/i.test(cardETxt), cardETxt.replace(/\s+/g, " ").slice(0, 300));
    check("總覽卡片的 agent 數不含內部 agent（資料分析師、技術文件寫手、未知 agent = 3）", (await cardE.getAttribute("data-agents")) === "3", await cardE.getAttribute("data-agents"));

    // 10 號項：保留天數
    await page.locator("#retention").waitFor({ timeout: T });
    const retTxt = await page.textContent("#retention"), retDays = await page.getAttribute("#retention", "data-retention-days");
    if (stub) check("總覽顯示保留天數（替身設 30 天 → 紀錄保留 30 天）", retTxt.includes("紀錄保留 30 天") && retDays === "30", retTxt);
    else check("總覽顯示保留天數（Worker 目前設定）", /紀錄保留 \d+ 天|紀錄永久保留/.test(retTxt) && /^\d+$/.test(retDays || ""), retTxt);

    // 5 號項：增量抓取
    const hasAfter = sid => ovUrls.some(u => { const a = new URL(u).searchParams.get("after") || ""; return a.split(",").some(x => x.startsWith(sid + ":")); });
    const tWait = Date.now();
    while (!hasAfter(sidA) && Date.now() - tWait < T) await page.waitForTimeout(250);
    check("總覽輪詢帶 after=<sid>:<id>、per=300（增量抓取）", hasAfter(sidA) && ovUrls.some(u => new URL(u).searchParams.get("per") === "300"), ovUrls.slice(-2).join(" "));
    const nBefore = (await Promise.all(ovResp)).length;
    await addEvents("e2e-test-session-A", [{ hook_event_name: "PreToolUse", agent_id: "agqa1", agent_type: "qa-manager", tool_name: "Read", tool_input: { file_path: "/repo/INCR-MARKER.md" } }]);
    await cardA.locator(".who", { hasText: "INCR-MARKER" }).waitFor({ timeout: T });
    const incr = (await Promise.all(ovResp)).slice(nBefore).map(r => r.body && (r.body.sessions || []).find(s => s.sid === sidA)).filter(Boolean);
    check("新事件只抓增量（reset=false、只回 1 筆新的）", incr.some(s => s.reset === false && s.events.length === 1), JSON.stringify(incr.map(s => [s.reset, s.events.length])));
    check("總覽回應有 retention_days、truncated、sessions[].reset/skipped/n/last_ts", await (async () => {
      const b = (await Promise.all(ovResp)).slice(-1)[0].body;
      return b && typeof b.retention_days === "number" && typeof b.truncated === "boolean" && b.sessions.every(s => typeof s.reset === "boolean" && typeof s.skipped === "boolean" && Number.isFinite(s.n) && Number.isFinite(s.last_ts));
    })());
    check("總覽卡片的紀錄筆數用伺服器的 n", (await cardA.locator("[data-n]").getAttribute("data-n")) === String(A.length + 1));
    check("增量後總覽本輪派工人次仍是 3（視窗完整、不顯示 ≥）", (await cardA.locator("[data-round-dispatch]").getAttribute("data-round-dispatch")) === "3"
      && !(await cardA.locator("[data-round-dispatch]").getAttribute("data-partial")));

    if (stub) {
      // reset=true：新事件超過 per 筆 → 整個換掉視窗；視窗不完整時派工人次顯示「≥N」
      const cardF = page.locator(`#overview .card[data-session="${sidF}"]`);
      await cardF.locator("b", { hasText: "INCR-F" }).waitFor({ timeout: T });
      stub.setMaxPer(2);
      await addEvents("e2e-test-session-F-incr", [
        { hook_event_name: "PreToolUse", tool_name: "Agent", tool_input: { subagent_type: "cto", description: "F-D1", prompt: "F-D1" } },
        { hook_event_name: "PreToolUse", tool_name: "Agent", tool_input: { subagent_type: "qa-manager", description: "F-D2", prompt: "F-D2" } },
        { hook_event_name: "PreToolUse", tool_name: "Bash", tool_input: { command: "echo F-RESET-MARKER" } },
      ]);
      await cardF.locator("[data-partial]").waitFor({ timeout: T });
      const fLog = stub.overviewLog.map(l => l.sessions.find(s => s.sid === sidF)).filter(Boolean);
      const dTxt = await cardF.locator("[data-round-dispatch]").textContent();
      check("新事件超過 per 筆時 reset=true、視窗整個換掉", fLog.some(s => s.reset === true && s.n_events === 2) && (await cardF.textContent()).includes("F-RESET-MARKER"), JSON.stringify(fLog.slice(-3)));
      check("視窗不完整（n > 視窗筆數）時派工人次顯示「≥N」", /≥1/.test(dTxt) && (await cardF.locator("[data-round-dispatch]").getAttribute("data-round-dispatch")) === "1", dTxt);
      stub.setMaxPer(300);

      // skipped=true：保留舊視窗、after 不動
      const afterOf = u => { const x = (new URL(u).searchParams.get("after") || "").split(",").find(p => p.startsWith(sidF + ":")); return x ? x.split(":")[1] : null; };
      const lastAfter = () => { for (let i = ovUrls.length - 1; i >= 0; i--) { const a = afterOf(ovUrls[i]); if (a) return a; } return null; };
      const afterF0 = String(Math.max(...stub.rows.filter(r => r.sid === sidF).map(r => r.id)));
      stub.setBudget(0);
      const logN = stub.overviewLog.length;
      await addEvents("e2e-test-session-F-incr", [{ hook_event_name: "PreToolUse", tool_name: "Bash", tool_input: { command: "echo F-SKIP-MARKER" } }]);
      const t1 = Date.now();
      while (Date.now() - t1 < T && stub.overviewLog.slice(logN).filter(l => (l.sessions.find(s => s.sid === sidF) || {}).skipped).length < 2) await page.waitForTimeout(250);
      const skippedSeen = stub.overviewLog.slice(logN).filter(l => (l.sessions.find(s => s.sid === sidF) || {}).skipped).length >= 2;
      check("skipped=true 時保留舊視窗（卡片內容不變）、after 不動", skippedSeen && lastAfter() === afterF0 && (await cardF.locator("[data-partial]").count()) === 1
        && !(await cardF.textContent()).includes("F-SKIP-MARKER"), `skipped=${skippedSeen} after ${afterF0}→${lastAfter()}`);
      stub.setBudget(Infinity);
      await cardF.locator(".who", { hasText: "F-SKIP-MARKER" }).waitFor({ timeout: T });
      const fLast = stub.overviewLog.map(l => l.sessions.find(s => s.sid === sidF)).filter(Boolean).slice(-1)[0];
      check("預算恢復後從原本的 after 接著抓（reset=false）", Number(lastAfter()) > Number(afterF0) || (fLast && fLast.reset === false), JSON.stringify(fLast));

      // 保留天數 0 → 永久保留
      stub.setRetention(0);
      await page.locator("#retention", { hasText: "紀錄永久保留" }).waitFor({ timeout: T });
      check("retention_days = 0 顯示「紀錄永久保留」", true);
    } else {
      console.log("SKIP  reset/skipped/保留天數切換（要替身才能控制；對真 Worker 略過）");
    }

    // 對話頁：特殊 agent_id
    await cardD.click();
    await page.click("#tab-tree");
    await page.locator("#tree", { hasText: "測試工程師" }).waitFor({ timeout: T });
    const treeD = await page.textContent("#tree");
    check("agent_id 為 __proto__ / constructor / toString 的 agent 都出現在派工樹", ["審查員", "紅隊", "測試工程師"].every(n => treeD.includes(n)) && !treeD.includes("外包"), treeD.slice(0, 300));
    await page.click("#tab-log");
    await page.locator("#log", { hasText: "TOSTRING-MARKER" }).waitFor({ timeout: T });
    const logD = await page.textContent("#log");
    check("紀錄看得到三個特殊 agent 的事件，原型名稱的事件名稱不會變成程式碼", logD.includes("CTOR-MARKER") && logD.includes("PROTO-DONE") && !/function|native code/.test(logD));
    check("對話頁處理後 Object.prototype 沒有被汙染", (await polluted()).length === 0, (await polluted()).join(","));
    await page.click("#tab-tree");
    await page.click('#tree button.node:has-text("審查員")');
    await page.locator(".sheet", { hasText: "PROTO-DONE" }).waitFor({ timeout: T });
    check("點 agent_id=__proto__ 的節點能打開詳細資料", true);
    await page.click('.sheet .close');

    // 對話頁：未知 agent、Claude Code 內部 agent 隱藏、之後才知道類型要照常顯示
    await page.selectOption("#sessionSel", sidE);
    await page.click("#tab-office");
    await page.locator('#rooms [data-room="unknown"]').waitFor({ timeout: T });
    const roomsE = await page.textContent("#rooms");
    check("SubagentStop 先到、沒帶類型：用同一 agent_id 已知的類型（資料分析師）",
      await page.locator('#rooms .tile[data-type="data-analyst"].done').count() === 1, roomsE.slice(0, 200));
    check("SubagentStart 沒帶類型：用派工時的 subagent_type（技術文件寫手）", await page.locator('#rooms .tile[data-type="tech-writer"].working').count() === 1);
    check("有 SubagentStart 但不知道類型時顯示「未知 agent」，不歸為外包", roomsE.includes("未知 agent") && !roomsE.includes("外包") && !/unknown/i.test(roomsE.replace(/data-room="unknown"/g, "")), roomsE.slice(-200));
    const unknownTile = page.locator('#rooms [data-room="unknown"] .tile');
    check("「未知 agent」只有 1 位（內部 agent 沒有被算進去）", (await unknownTile.count()) === 1 && !(await unknownTile.locator(".badge.n").count()));
    check("對話頁「這輪出動」不含內部 agent（3 人）", (await page.getAttribute("#statActive", "data-n")) === "3", await page.getAttribute("#statActive", "data-n"));
    await page.click("#tab-tree");
    await page.locator("#tree", { hasText: "技術文件寫手" }).waitFor({ timeout: T });
    check("派工樹不含內部 agent（老闆 + 3 位）", (await page.locator("#tree button.node").count()) === 4, String(await page.locator("#tree button.node").count()));
    await page.click("#tab-log");
    await page.locator("#log", { hasText: "E5-NOTYPE" }).waitFor({ timeout: T });
    const logEAll = await page.textContent("#log");
    check("紀錄頁不出現內部 agent 的事件（E3 的動作、回報；還不知道類型的 E4 回報）", !/E3-INTERNAL|E3-TOOL|E4-REPORT/.test(logEAll));
    const logE = (await page.locator("#log .what").allTextContents()).join(" | ");
    check("紀錄頁不出現 unknown / 外包", !/外包|unknown/.test(logE), logE.slice(0, 200));
    await addEvents("e2e-test-session-E-unknown", [{ hook_event_name: "PreToolUse", agent_id: "agE4", agent_type: "ux-designer", tool_name: "Read", tool_input: { file_path: "/repo/E4-LATE.md" } }]);
    await page.locator("#log", { hasText: "E4-LATE" }).waitFor({ timeout: T });
    await page.waitForFunction(() => { const r = [...document.querySelectorAll("#log details.ev")].find(d => d.textContent.includes("E4-REPORT")); return r && r.querySelector(".what b").textContent === "UX 設計師"; }, null, { timeout: T });
    check("之後才知道類型：原本隱藏的 SubagentStop 照常顯示成 UX 設計師", true);
    check("知道 agE4 類型後 agE3 仍然隱藏", !/E3-INTERNAL|E3-TOOL/.test(await page.textContent("#log")));
    await page.click("#tab-overview");
    await cardA.locator("b", { hasText: P2 }).waitFor({ timeout: T });

    // 6. 對話頁（辦公室）＋本輪派工人次
    await cardA.click();
    await page.locator("#promptTxt", { hasText: P2 }).waitFor({ timeout: T });
    check("點總覽卡片進入對話頁，顯示這一輪的指令", true);
    await page.locator("#roundDispatch b", { hasText: /^3$/ }).waitFor({ timeout: T });
    check("對話頁顯示本輪派工人次 = 3（系統訊息不重算、含子代理派工）", true);
    check("對話下拉選單標題 = 第一句主對話指令", (await page.locator(`#sessionSel option[value="${sidA}"]`).textContent()).includes(P1.slice(0, 10)));
    await shot("5-office.png");

    // 7. 派工樹
    await page.click("#tab-tree");
    await page.locator("#tree", { hasText: "前端組長" }).waitFor({ timeout: T });
    const treeTxt = await page.textContent("#tree");
    check("派工樹有 技術長 → 前端組長、品保經理", treeTxt.includes("技術長") && treeTxt.includes("前端組長") && treeTxt.includes("品保經理"), treeTxt.slice(0, 200));
    check("前端組長掛在技術長底下", await page.locator('#tree li:has(> button.node:has-text("技術長")) li button.node:has-text("前端組長")').count() > 0);
    await shot("6-tree.png");

    // 8. 紀錄
    await page.click("#tab-log");
    await page.locator("#log", { hasText: "BASH-MARKER-e2e" }).waitFor({ timeout: T });
    check("紀錄看得到 Bash 指令", true);
    await page.click('.chip[data-f="think"]');
    await page.locator("#log", { hasText: "THINK-MARKER" }).waitFor({ timeout: T });
    check("紀錄看得到思考（Thinking）事件", true);
    await page.click('.chip[data-f="all"]');
    await shot("7-log.png");

    // 9. XSS：解密後內容不可信
    await page.selectOption("#sessionSel", sidB);
    await page.locator("#log", { hasText: "XSS 測試" }).waitFor({ timeout: T });
    await page.click("#tab-overview");
    await page.locator(`#overview .card[data-session="${sidB}"]`).waitFor({ timeout: T });
    const xss = await page.evaluate(() => ({ flag: window.__xss, imgs: document.querySelectorAll("main img, #sheetRoot img").length, scripts: document.querySelectorAll("main script").length }));
    check("XSS 內容沒有被執行、沒有產生 img/script 元素", xss.flag === undefined && xss.imgs === 0 && xss.scripts === 0, JSON.stringify(xss));

    // 10. 重新整理：預設只存 sessionStorage，同分頁重新整理還在；舊版 office_e2e_keys 載入時清掉
    const stored = await page.evaluate(() => ({ s: sessionStorage.getItem("office_e2e_privkeys"), l: localStorage.getItem("office_e2e_privkeys") }));
    const storedList = JSON.parse(stored.s || "[]");
    check("沒勾「記住」時私鑰只存在 sessionStorage（3 把、存去掉空白後的正規字串）", !!stored.s && !stored.l && storedList.length === 3 && storedList.includes(key.privkey), JSON.stringify(storedList.map(x => x.slice(0, 8))));
    await page.evaluate(() => { localStorage.setItem("office_e2e_keys", JSON.stringify(["00".repeat(32)])); sessionStorage.setItem("office_e2e_keys", "[]"); });
    await page.reload();
    await cardA.locator("b", { hasText: P2 }).waitFor({ timeout: T });
    check("同一分頁重新整理後不用重輸私鑰", true);
    check("載入時清掉舊版的 office_e2e_keys（localStorage 和 sessionStorage）", await page.evaluate(() => localStorage.getItem("office_e2e_keys") === null && sessionStorage.getItem("office_e2e_keys") === null));
    const page2 = await ctx.newPage();
    await page2.goto(BASE + "/");
    await page2.locator("#keyNotice", { hasText: "請先輸入解密私鑰" }).waitFor({ timeout: T });
    check("沒勾「記住」時，新分頁不會有私鑰", true);

    // 11. 記住這台裝置 → localStorage；清除金鑰
    await page.click("#keyBtn");
    await page.click("#keyClear");
    await page.locator("#keyNotice", { hasText: "請先輸入解密私鑰" }).waitFor({ timeout: T });
    check("清除私鑰後回到要求輸入私鑰", (await page.locator("#keyList li").count()) === 0);
    const ovMark = ovUrls.length;
    await page.check("#keyRemember");
    await page.fill("#keyInput", key.privkey);
    await page.click("#keyAdd");
    await cardA.locator("b", { hasText: P2 }).waitFor({ timeout: T });
    const firstAfterClear = ovUrls.slice(ovMark)[0] || "";
    check("清除私鑰再加回後，總覽重新全量抓（第一個請求不帶 after）", !!firstAfterClear && !new URL(firstAfterClear).searchParams.get("after"), firstAfterClear);
    const stored2 = await page.evaluate(() => ({ s: sessionStorage.getItem("office_e2e_privkeys"), l: localStorage.getItem("office_e2e_privkeys") }));
    check("勾「記住這台裝置」改存 localStorage", !!stored2.l && !stored2.s);
    await page2.reload();
    await page2.locator(`#overview .card[data-session="${sidA}"] b`, { hasText: P2 }).waitFor({ timeout: T });
    check("記住後新分頁自動能解密", true);
    await page.click("#keyBtn").catch(() => {});
    if (!(await page.locator("#keyPanel").isVisible())) await page.click("#keyBtn");
    await page.click("#keyClear");
    const stored3 = await page.evaluate(() => ({ s: sessionStorage.getItem("office_e2e_privkeys"), l: localStorage.getItem("office_e2e_privkeys") }));
    check("清除私鑰會同時清掉 localStorage 和 sessionStorage", !stored3.s && !stored3.l);
    await page2.close();

    // 12. 不支援 X25519 的瀏覽器：把 crypto.subtle 的 X25519 弄壞來模擬，要有清楚提示、不能靜默失敗
    const ctxNoX = await browser.newContext({ locale: "zh-TW" });
    ctxNoX.on("request", req => { requests.push((async () => ({ url: req.url(), headers: await req.allHeaders().catch(() => req.headers()), body: req.postData() || "" }))()); });
    ctxNoX.on("page", watch);
    await ctxNoX.addInitScript(() => {
      if (typeof SubtleCrypto === "undefined") return; // 非 secure context 的頁面沒有 SubtleCrypto
      const P = SubtleCrypto.prototype;
      const isX = a => String(typeof a === "string" ? a : (a && a.name) || "").toUpperCase() === "X25519";
      for (const m of ["generateKey", "importKey", "deriveBits", "deriveKey"]) {
        const orig = P[m];
        P[m] = function (...args) {
          if (isX(m === "importKey" ? args[2] : args[0])) return Promise.reject(new DOMException("Algorithm: Unrecognized name", "NotSupportedError"));
          return orig.apply(this, args);
        };
      }
    });
    const pNoX = await ctxNoX.newPage();
    await pNoX.goto(BASE + "/?k=" + encodeURIComponent(VIEW));
    await pNoX.locator("#keyNotice", { hasText: "不支援 X25519" }).waitFor({ timeout: T });
    const noXTxt = await pNoX.textContent("#keyNotice");
    check("不支援 X25519 時頁面上方有清楚提示（含建議的瀏覽器版本）", /Chrome 133\+/.test(noXTxt) && /Firefox 130\+/.test(noXTxt) && /Safari 17\+/.test(noXTxt), noXTxt);
    await pNoX.fill("#keyInput", key.privkey);
    await pNoX.click("#keyAdd");
    await pNoX.locator("#keyMsg", { hasText: "不支援 X25519" }).waitFor({ timeout: T });
    check("不支援 X25519 時貼私鑰會直接說明原因、不加入", (await pNoX.locator("#keyList li").count()) === 0);
    await ctxNoX.close();

    // 13. 安全檢查：所有 request
    await page.waitForTimeout(500);
    const reqs = await Promise.all(requests);
    const needles = [...keyForms(key), ...keyForms(wrong), ...keyForms(oldKey), mismatchPriv, mismatchPriv.slice(8), encodeURIComponent(mismatchPriv)].filter(s => s.length >= 40);
    const leaks = reqs.filter(r => { const hay = r.url + "\n" + JSON.stringify(r.headers) + "\n" + r.body; return needles.some(n => hay.includes(n)); });
    check(`所有 request（${reqs.length} 個）的 URL/header/body 都找不到私鑰（整串、body、URL 編碼、d 的 hex/base64/base64url）`, reqs.length > 0 && leaks.length === 0, leaks.map(r => r.url).join(" "));
    const external = reqs.filter(r => { try { return new URL(r.url).origin !== baseOrigin; } catch { return !/^(data|blob|about):/.test(r.url); } });
    check("沒有對外部網域的請求", external.length === 0, external.map(r => r.url).join(" "));
    const xssReq = reqs.filter(r => /xss-probe/.test(r.url));
    check("XSS 測試的圖片網址沒有被請求", xssReq.length === 0, xssReq.map(r => r.url).join(" "));
    const csp = consoleErrs.filter(t => /CSPV|Content Security Policy/i.test(t));
    check("沒有 CSP 違規", csp.length === 0, csp.join(" | "));
    check("沒有未捕捉的頁面錯誤", pageErrs.length === 0, pageErrs.join(" | "));
    const otherErr = consoleErrs.filter(t => !/CSPV|Content Security Policy/i.test(t));
    if (otherErr.length) console.log("（console error 參考，不算失敗）：" + otherErr.slice(0, 5).join(" | "));
    void sidB;
  } finally {
    await browser.close();
    if (stub) await stub.close();
  }
  const failed = results.filter(r => !r.ok).length;
  console.log(`\n${results.length - failed}/${results.length} 通過`);
  process.exit(failed ? 1 : 0);
}

main().catch(e => { console.error("FAIL  " + (e.stack || e.message || e)); const f = results.filter(r => !r.ok).length; console.log(`\n${results.length - f}/${results.length} 通過（中途中止）`); process.exit(1); });

// 監控後台的上限常數與純函式（不 import 任何東西，Worker 和 Node 測試都能直接載入）。

// 與 .claude/hooks/office_config.py 的 E2E_MAX_BLOB 同一個值；32800 字元 base64url = 24600 bytes
// = 1（版本 0x02）+32（臨時公鑰）+12（nonce）+16（tag）+ 明文上限 24539 bytes
// （hook 端 office_hook.py MAX_EVENT_BYTES=24000 再加少量欄位）
export const MAX_BLOB_CHARS = 32800;

// 事件 ts 與伺服器時間最多差 10 分鐘，超過整包 400。
export const MAX_SKEW_MS = 600000;

// /api/overview 一次回傳的 blob 字元總量上限。
export const OVERVIEW_MAX_CHARS = 4000000;

// 每日上限預設值（wrangler.toml [vars] 的 DAILY_MAX_EVENTS / DAILY_MAX_BYTES 格式不對時用這兩個）。
// 依 Cloudflare 免費方案（Durable Objects SQLite 每天寫入 10 萬列、帳號總儲存 5 GB）算出，理由見 wrangler.toml。
export const DAILY_MAX_EVENTS_DEFAULT = 5000;
export const DAILY_MAX_BYTES_DEFAULT = 25000000;

// after 參數最多看幾組（= overview 最多回傳的對話數）。
export const AFTER_MAX_PAIRS = 24;

const AFTER_PAIR_RE = /^([0-9a-f]{32}):(\d+)$/;
const POS_INT_RE = /^\d+$/;

// 只接受正整數字串（trim 後全是數字、> 0、是安全整數）；number 型別先 String(v) 再套同規則。
// 其他一律回 def：未設、空字串、0、負數、小數、"1e5"、"30d"、"abc"、非字串非數字。
export function parsePositiveIntVar(v, def) {
  let s;
  if (typeof v === "string") s = v;
  else if (typeof v === "number") s = String(v);
  else return def;
  s = s.trim();
  if (!POS_INT_RE.test(s)) return def;
  const n = Number(s);
  if (!Number.isSafeInteger(n) || n <= 0) return def;
  return n;
}

// RETENTION_DAYS：正整數 = 保留天數；其他（含未設）= 0 = 永久保留。
export function parseRetentionDays(v) {
  return parsePositiveIntVar(v, 0);
}

// after=<sid>:<id>,<sid>:<id>,... → Map(sid → id)。
// 以逗號切開只看前 24 組；格式不合（sid 不是 32 位小寫 hex、id 不是非負的安全整數）的組忽略；同 sid 以最後一個為準。
export function parseAfter(v) {
  const out = new Map();
  if (typeof v !== "string" || v === "") return out;
  for (const part of v.split(",", AFTER_MAX_PAIRS)) {
    const m = AFTER_PAIR_RE.exec(part);
    if (!m) continue;
    const id = Number(m[2]);
    if (!Number.isSafeInteger(id)) continue;
    out.delete(m[1]); // 讓 Map 的順序也反映「最後一個」
    out.set(m[1], id);
  }
  return out;
}

// 伺服器 UTC 日，格式 YYYY-MM-DD。
export function utcDay(ms) {
  return new Date(ms).toISOString().slice(0, 10);
}

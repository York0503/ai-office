// 互通測試（e2e v2，非對稱）：Python（.claude/hooks/office_config.py）用公鑰加密，
// Chromium 的 WebCrypto 用 dashboard.html 裡 <script id="office-crypto"> 同一份程式碼、用私鑰解密。
//
// 執行：node office/test/interop_test.mjs
//   INTEROP_REFERENCE=1  改用 interop_gen.py 內建的參考實作（office_config 還沒寫好時開發用；正式驗收不要加）
// 另外有一組「鑰匙格式共用測試向量」：同一批字串分別給 Python 的 parse_e2e_pubkey / parse_e2e_privkey
// 和 dashboard 的 OfficeCrypto.parsePubKey / parsePrivKey（+ importPrivKey 驗 d 與 pub 相符），
// 結果必須和預期一致、兩邊也一致。
import { spawnSync, execSync } from "node:child_process";
import { createRequire } from "node:module";
import { createHash, generateKeyPairSync } from "node:crypto";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import path from "node:path";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const DASHBOARD = path.join(HERE, "..", "src", "dashboard.html");

function loadPlaywright() {
  const req = createRequire(import.meta.url);
  try { return req("playwright"); } catch { /* 全域安裝 */ }
  const root = execSync("npm root -g", { encoding: "utf8" }).trim();
  return createRequire(path.join(root, "noop.js"))("playwright");
}

export function extractCryptoScript(html) {
  const m = html.match(/<script[^>]*\bid="office-crypto"[^>]*>([\s\S]*?)<\/script>/);
  if (!m) throw new Error("dashboard.html 裡找不到 <script id=\"office-crypto\">");
  return m[1];
}

// 用 Node 產生一組 X25519 金鑰，組成規格字串（不經過 Python）
export function nodeKeyPair() {
  const { privateKey } = generateKeyPairSync("x25519");
  const jwk = privateKey.export({ format: "jwk" });
  const d = Buffer.from(jwk.d, "base64url"), pub = Buffer.from(jwk.x, "base64url");
  return keyStrings(d, pub);
}
export function keyStrings(d, pub) {
  return {
    d, pub,
    privkey: "AIO-SK1-" + Buffer.concat([d, pub]).toString("base64url"),
    pubkey: "AIO-PK1-" + pub.toString("base64url"),
    fp: createHash("sha256").update(pub).digest("hex").slice(0, 8),
  };
}

// 改 base64url 最後一個字元的低位元（正規編碼時這些位元一定是 0）→ 非正規編碼，解碼結果不變
function nonCanonical(body) {
  const A = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_";
  return body.slice(0, -1) + A[A.indexOf(body.slice(-1)) | 1];
}

// 鑰匙格式規則（規格 e2e v2）：只去前後 ASCII 空白；前綴大小寫敏感；body 只能 [A-Za-z0-9_-]、長度剛好、正規編碼；
// 私鑰內的 pub 必須等於 X25519(d)。
export function keyFormatVectors(k, other) {
  const pubBody = k.pub.toString("base64url"), privBody = Buffer.concat([k.d, k.pub]).toString("base64url");
  const pubHex = k.pub.toString("hex"), privHex = k.d.toString("hex") + pubHex;
  const pub = [
    { name: "公鑰：正確", text: k.pubkey, want: pubHex },
    { name: "公鑰：前後 ASCII 空白（含 \\v \\f）", text: " \t\n" + k.pubkey + "\r\n\v\f ", want: pubHex },
    { name: "公鑰：U+00A0 包住", text: " " + k.pubkey + " ", want: null },
    { name: "公鑰：U+3000 包住", text: "　" + k.pubkey + "　", want: null },
    { name: "公鑰：BOM 開頭", text: "﻿" + k.pubkey, want: null },
    { name: "公鑰：前綴小寫", text: "aio-pk1-" + pubBody, want: null },
    { name: "公鑰：前綴版本錯（PK2）", text: "AIO-PK2-" + pubBody, want: null },
    { name: "公鑰：沒有前綴", text: pubBody, want: null },
    { name: "公鑰：body 少 1 字", text: "AIO-PK1-" + pubBody.slice(0, -1), want: null },
    { name: "公鑰：body 多 1 字", text: k.pubkey + "A", want: null },
    { name: "公鑰：加了 = padding", text: k.pubkey + "=", want: null },
    { name: "公鑰：非正規編碼", text: "AIO-PK1-" + nonCanonical(pubBody), want: null },
    { name: "公鑰：標準 base64 字元 +", text: "AIO-PK1-+" + pubBody.slice(1), want: null },
    { name: "公鑰：中間有空白", text: "AIO-PK1-" + pubBody.slice(0, 20) + " " + pubBody.slice(21), want: null },
    { name: "公鑰：拿私鑰當公鑰", text: k.privkey, want: null },
    { name: "公鑰：空字串", text: "", want: null },
  ];
  const mismatch = "AIO-SK1-" + Buffer.concat([k.d, other.pub]).toString("base64url");
  const priv = [
    { name: "私鑰：正確", text: k.privkey, want: privHex },
    { name: "私鑰：前後 ASCII 空白（含 \\v \\f）", text: "\n\t " + k.privkey + " \r\n\v\f", want: privHex },
    { name: "私鑰：U+00A0 包住", text: " " + k.privkey + " ", want: null },
    { name: "私鑰：U+3000 包住", text: "　" + k.privkey + "　", want: null },
    { name: "私鑰：前綴小寫", text: "aio-sk1-" + privBody, want: null },
    { name: "私鑰：前綴錯（拿公鑰）", text: k.pubkey, want: null },
    { name: "私鑰：body 少 1 字", text: "AIO-SK1-" + privBody.slice(0, -1), want: null },
    { name: "私鑰：body 多 1 字", text: k.privkey + "A", want: null },
    { name: "私鑰：非正規編碼", text: "AIO-SK1-" + nonCanonical(privBody), want: null },
    { name: "私鑰：標準 base64 字元 /", text: "AIO-SK1-/" + privBody.slice(1), want: null },
    { name: "私鑰：內含的 pub 與 d 不符", text: mismatch, want: null },
    { name: "私鑰：只有空白", text: "   ", want: null },
  ];
  return { pub, priv };
}

export function pyGen(mode, req) {
  const args = [path.join(HERE, "interop_gen.py"), mode];
  if (process.env.INTEROP_REFERENCE === "1") args.push("--reference");
  const r = spawnSync("python3", args, { input: JSON.stringify(req), encoding: "utf8" });
  if (r.status !== 0) throw new Error(`interop_gen.py ${mode} 失敗（exit ${r.status}）：${r.stderr.trim()}`);
  return JSON.parse(r.stdout);
}
export const pyEncrypt = pyGen; // 舊名稱

const results = [];
function check(name, ok, detail = "") {
  results.push({ name, ok: !!ok });
  console.log(`${ok ? "PASS" : "FAIL"}  ${name}${!ok && detail ? "  — " + detail : ""}`);
}

async function main() {
  const gk = pyGen("genkeys", {});
  const parsedGk = /^AIO-SK1-([A-Za-z0-9_-]{86})$/.exec(gk.privkey);
  check("Python genkeys 產生 AIO-SK1- / AIO-PK1- 字串", !!parsedGk && /^AIO-PK1-[A-Za-z0-9_-]{43}$/.test(gk.pubkey), `${gk.privkey && gk.privkey.slice(0, 8)}… ${gk.pubkey && gk.pubkey.slice(0, 8)}…`);
  const raw = Buffer.from(parsedGk ? parsedGk[1] : "", "base64url");
  const key = keyStrings(raw.subarray(0, 32), raw.subarray(32, 64));
  check("Python genkeys 的公鑰 = 私鑰內的 pub、指紋 = SHA-256(pub)[:8]", key.pubkey === gk.pubkey && key.fp === gk.fp, `fp py=${gk.fp} node=${key.fp}`);
  const wrong = nodeKeyPair(), other = nodeKeyPair();

  const gen = pyGen("vectors", { pubkey: key.pubkey });
  console.log(`Python 端：${gen.reference ? "參考實作（INTEROP_REFERENCE=1，非 office_config）" : "office_config（正式）"}；向量 ${gen.vectors.length} 筆`);
  // Python 自己用私鑰解回來（e2e_decrypt）
  const pyDec = pyGen("decrypt", { privkey: key.privkey, items: gen.vectors.map(v => ({ sid: v.sid, ts: v.ts, blob: v.blob })) }).results;
  check("Python e2e_decrypt 解得回 e2e_encrypt 的明文", gen.vectors.every((v, i) => pyDec[i] === v.plaintext));
  const pyDecBad = pyGen("decrypt", { privkey: key.privkey, items: gen.vectors.map(v => ({ sid: v.sid, ts: v.ts + 1, blob: v.blob })) }).results;
  const pyDecWrong = pyGen("decrypt", { privkey: wrong.privkey, items: gen.vectors.map(v => ({ sid: v.sid, ts: v.ts, blob: v.blob })) }).results;
  check("Python e2e_decrypt：竄改 ts 或錯誤私鑰回傳 null", pyDecBad.every(x => x === null) && pyDecWrong.every(x => x === null));
  // 鑰匙格式向量（Python 端）
  const kv = keyFormatVectors(key, other);
  const pyPub = pyGen("parse", { kind: "pub", keys: kv.pub.map(v => v.text) }).results;
  const pyPriv = pyGen("parse", { kind: "priv", keys: kv.priv.map(v => v.text) }).results;

  const { chromium } = loadPlaywright();
  const browser = await chromium.launch();
  try {
    const page = await browser.newPage();
    // WebCrypto 只在 secure context 可用；用攔截回應的方式開一個 http://localhost 頁面（不會真的連網）
    await page.route("http://localhost/interop", r => r.fulfill({ contentType: "text/html", body: "<!doctype html><title>interop</title>" }));
    await page.goto("http://localhost/interop");
    await page.addScriptTag({ content: extractCryptoScript(readFileSync(DASHBOARD, "utf8")) });
    check("頁面是 secure context、有 crypto.subtle", await page.evaluate(() => isSecureContext && !!crypto.subtle));
    check("OfficeCrypto.x25519Supported() = true（Chromium）", await page.evaluate(() => window.OfficeCrypto.x25519Supported()));

    const out = await page.evaluate(async ({ priv, wrongPriv, vectors, pubTexts, privTexts }) => {
      const OC = window.OfficeCrypto;
      const right = await OC.loadPrivKey(priv);
      const bad = await OC.loadPrivKey(wrongPriv);
      const tryDec = async (k, sid, ts, blob) => { try { return { ok: true, obj: await OC.decryptBlob(k, sid, ts, blob) }; } catch (e) { return { ok: false, err: String(e && e.name || e) }; } };
      const flip = (blob, pos, x = 0x01) => { const b = OC.b64decode(blob); b[pos] ^= x; return OC.b64urlEncode(b); };
      const withByte0 = (blob, v) => { const b = OC.b64decode(blob); b[0] = v; return OC.b64urlEncode(b); };
      const res = [];
      for (const v of vectors) {
        const r = { session_id: v.session_id };
        const raw = OC.b64decode(v.blob);
        const d = await tryDec(right, v.sid, v.ts, v.blob);
        r.decrypt = d.ok && JSON.stringify(d.obj) === JSON.stringify(JSON.parse(v.plaintext));
        r.layout = raw.length === 1 + 32 + 12 + new TextEncoder().encode(v.plaintext).length + 16 && raw[0] === 2;
        r.noPadding = /^[A-Za-z0-9_-]+$/.test(v.blob);
        r.sidHash = (await OC.sidHash(right, v.session_id)) === v.sid;
        r.wrongKeyFails = !(await tryDec(bad, v.sid, v.ts, v.blob)).ok;
        r.aadTsFails = !(await tryDec(right, v.sid, v.ts + 1, v.blob)).ok;
        r.aadSidFails = !(await tryDec(right, v.sid.replace(/^./, c => c === "0" ? "1" : "0"), v.ts, v.blob)).ok;
        r.versionFails = !(await tryDec(right, v.sid, v.ts, withByte0(v.blob, 0x03))).ok && !(await tryDec(right, v.sid, v.ts, withByte0(v.blob, 0x01))).ok;
        r.epkFails = !(await tryDec(right, v.sid, v.ts, flip(v.blob, 1))).ok && !(await tryDec(right, v.sid, v.ts, flip(v.blob, 32, 0x40))).ok;
        r.nonceFails = !(await tryDec(right, v.sid, v.ts, flip(v.blob, 33))).ok;
        r.ctFlipFails = !(await tryDec(right, v.sid, v.ts, flip(v.blob, 45))).ok;
        r.tagFlipFails = !(await tryDec(right, v.sid, v.ts, flip(v.blob, raw.length - 1))).ok;
        r.shortFails = !(await tryDec(right, v.sid, v.ts, OC.b64urlEncode(raw.slice(0, 60)))).ok;
        const any = await OC.decryptAny([bad, right], v.sid, v.ts, v.blob);
        r.secondKey = !!any && any.index === 1 && JSON.stringify(any.obj) === JSON.stringify(JSON.parse(v.plaintext));
        r.allWrongNull = (await OC.decryptAny([bad], v.sid, v.ts, v.blob)) === null;
        res.push(r);
      }
      const parsePub = pubTexts.map(t => { const p = OC.parsePubKey(t); return p ? OC.hex(p) : null; });
      const parsePriv = [];
      for (const t of privTexts) {
        const p = OC.parsePrivKey(t);
        if (!p) { parsePriv.push(null); continue; }
        const h = OC.hex(p.d) + OC.hex(p.pub);
        let ok = false;
        try { await OC.importPrivKey(p); ok = true; } catch (e) { ok = false; }
        parsePriv.push(ok ? h : null);
      }
      // 匯入後的 CryptoKey 不可匯出、回傳物件不含 d
      const nonExtractable = right.priv.extractable === false && !("d" in right) && Object.keys(right).sort().join(",") === "fp,priv,pub,sidKey";
      const pubWarn = OC.looksLikePubKey(" " + pubTexts[0]) && !OC.looksLikePubKey(privTexts[0]);
      return { res, parsePub, parsePriv, fp: right.fp, nonExtractable, pubWarn };
    }, { priv: key.privkey, wrongPriv: wrong.privkey, vectors: gen.vectors, pubTexts: kv.pub.map(v => v.text), privTexts: kv.priv.map(v => v.text) });

    const props = ["decrypt", "layout", "noPadding", "sidHash", "wrongKeyFails", "aadTsFails", "aadSidFails", "versionFails", "epkFails", "nonceFails", "ctFlipFails", "tagFlipFails", "shortFails", "secondKey", "allWrongNull"];
    const label = { decrypt: "解密內容一致", layout: "blob 格式 0x02‖e_pk32‖nonce12‖ct‖tag16", noPadding: "base64url 無 padding", sidHash: "sid_hash 與 Python 一致",
      wrongKeyFails: "錯誤私鑰解不開", aadTsFails: "AAD 竄改 ts 解不開", aadSidFails: "AAD 竄改 sid 解不開", versionFails: "版本 byte 改成 0x03 / 0x01 解不開",
      epkFails: "竄改臨時公鑰 e_pk 解不開", nonceFails: "竄改 nonce 解不開", ctFlipFails: "密文翻 1 bit 解不開", tagFlipFails: "tag 翻 1 bit 解不開",
      shortFails: "少於 61 bytes 的 blob 解不開", secondKey: "兩把私鑰時第二把才對也能解", allWrongNull: "全部私鑰都錯回傳 null" };
    for (const p of props) {
      const bad = out.res.filter(r => !r[p]).map(r => r.session_id);
      check(`${label[p]}（${out.res.length} 筆，含中文/emoji）`, out.res.length > 0 && !bad.length, bad.join(", "));
    }
    check("dashboard 指紋 = Python e2e_fingerprint", out.fp === gk.fp, `dashboard=${out.fp} Python=${gk.fp}`);
    check("匯入的私鑰 CryptoKey 不可匯出、回傳物件不含 d", out.nonExtractable);
    check("looksLikePubKey 認得公鑰（給「這是公鑰，請貼私鑰」提示用）", out.pubWarn);
    const mismatched = [];
    const cmp = (list, py, js) => list.forEach((v, i) => {
      check(`鑰匙向量「${v.name}」Python = 預期（${v.want ? "有效" : "無效"}）`, py[i] === v.want, `Python=${py[i]}`);
      const ok = js[i] === v.want && js[i] === py[i];
      if (!ok) mismatched.push(v.name);
      check(`鑰匙向量「${v.name}」dashboard 與 Python 一致`, ok, `dashboard=${js[i]} Python=${py[i]}`);
    });
    cmp(kv.pub, pyPub, out.parsePub);
    cmp(kv.priv, pyPriv, out.parsePriv);
    if (mismatched.length) console.log(`\n與 Python 不一致的鑰匙向量：${mismatched.join("、")}`);
  } finally {
    await browser.close();
  }
  const failed = results.filter(r => !r.ok).length;
  console.log(`\n${results.length - failed}/${results.length} 通過`);
  process.exit(failed ? 1 : 0);
}

if (process.argv[1] && fileURLToPath(import.meta.url) === path.resolve(process.argv[1])) {
  main().catch(e => { console.error(e.message || e); process.exit(1); });
}

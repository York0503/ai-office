#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""互通測試的 Python 端（e2e v2，非對稱）：用 .claude/hooks/office_config.py 的 e2e 函式加密、解密、解析鑰匙。

由 office/test/interop_test.mjs 和 dashboard_test.mjs 呼叫，不直接給人用。
鑰匙一律從 stdin（JSON）傳入，不放在命令列參數，避免出現在程序列表。

用法（stdin 一個 JSON 物件，stdout 一個 JSON 物件）：
  vectors  < {"pubkey": "AIO-PK1-...", "ts0": 可選}             → {"reference": bool, "vectors": [{session_id, sid, ts, plaintext, blob}]}
  encrypt  < {"pubkey": "...", "events": [{session_id, ts, obj}]}  → {"reference": bool, "events": [{ts, sid, blob}]}
  decrypt  < {"privkey": "...", "items": [{sid, ts, blob}]}        → {"results": [明文字串 | null]}
  parse    < {"kind": "pub"|"priv", "keys": [...]}                → {"results": [pub: 公鑰 hex | priv: d hex + pub hex | null]}
  genkeys  < {}                                                     → {"privkey": "...", "pubkey": "...", "fp": "..."}
  加 --reference：改用本檔內建、照規格（e2e v2）寫的參考實作（只供 office_config 還沒寫好時開發用；正式測試不要加）。
"""
import base64
import hashlib
import hmac
import json
import os
import pathlib
import sys
import types

sys.dont_write_bytecode = True
ROOT = pathlib.Path(__file__).resolve().parents[2]

NAMES = ("parse_e2e_pubkey", "parse_e2e_privkey", "format_e2e_pubkey", "format_e2e_privkey", "e2e_fingerprint",
         "e2e_sid_hash", "e2e_encrypt", "e2e_decrypt", "e2e_generate_keypair")


def _reference():
    """照 e2e v2 規格寫的參考實作，介面與 office_config 相同。"""
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF

    raw = serialization.Encoding.Raw

    def b64e(b):
        return base64.urlsafe_b64encode(b).decode("ascii").rstrip("=")

    def strict(body, n):
        if not isinstance(body, str) or len(body) != -(-n * 4 // 3):
            return None
        if any(c not in "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_" for c in body):
            return None
        try:
            b = base64.urlsafe_b64decode(body + "=" * (-len(body) % 4))
        except Exception:
            return None
        return b if len(b) == n and b64e(b) == body else None

    def pub_of(d):
        return X25519PrivateKey.from_private_bytes(d).public_key().public_bytes(raw, serialization.PublicFormat.Raw)

    def parse_e2e_pubkey(s):
        if not isinstance(s, str):
            return None
        s = s.strip(" \t\n\r\x0b\x0c")
        return strict(s[8:], 32) if s.startswith("AIO-PK1-") else None

    def parse_e2e_privkey(s):
        if not isinstance(s, str):
            return None
        s = s.strip(" \t\n\r\x0b\x0c")
        b = strict(s[8:], 64) if s.startswith("AIO-SK1-") else None
        if not b:
            return None
        d, pub = b[:32], b[32:]
        return (d, pub) if pub_of(d) == pub else None

    def sid_hash(pub, session_id):
        k = hmac.new(pub, b"ai-office e2e v2 sid", hashlib.sha256).digest()
        return hmac.new(k, session_id.encode("utf-8"), hashlib.sha256).hexdigest()[:32]

    def aes_key(shared, epk, pub):
        return HKDF(algorithm=hashes.SHA256(), length=32, salt=epk + pub, info=b"ai-office e2e v2").derive(shared)

    def encrypt(pub, sid, ts, plaintext, _eph=None, _nonce=None):
        esk = X25519PrivateKey.from_private_bytes(_eph) if _eph else X25519PrivateKey.generate()
        epk = esk.public_key().public_bytes(raw, serialization.PublicFormat.Raw)
        shared = esk.exchange(X25519PublicKey.from_public_bytes(pub))
        nonce = _nonce or os.urandom(12)
        ct = AESGCM(aes_key(shared, epk, pub)).encrypt(nonce, bytes(plaintext), f"aio2|{sid}|{ts}".encode("utf-8"))
        return b64e(b"\x02" + epk + nonce + ct)

    def decrypt(d, pub, sid, ts, blob):
        try:
            b = base64.urlsafe_b64decode(blob + "=" * (-len(blob) % 4))
            if len(b) < 61 or b[0] != 2:
                return None
            epk = b[1:33]
            shared = X25519PrivateKey.from_private_bytes(d).exchange(X25519PublicKey.from_public_bytes(epk))
            return AESGCM(aes_key(shared, epk, pub)).decrypt(b[33:45], b[45:], f"aio2|{sid}|{ts}".encode("utf-8"))
        except Exception:
            return None

    def generate():
        sk = X25519PrivateKey.generate()
        d = sk.private_bytes(raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())
        pub = pub_of(d)
        return "AIO-SK1-" + b64e(d + pub), "AIO-PK1-" + b64e(pub)

    return types.SimpleNamespace(
        parse_e2e_pubkey=parse_e2e_pubkey, parse_e2e_privkey=parse_e2e_privkey,
        format_e2e_pubkey=lambda pub: "AIO-PK1-" + b64e(pub), format_e2e_privkey=lambda d, pub: "AIO-SK1-" + b64e(d + pub),
        e2e_fingerprint=lambda pub: hashlib.sha256(pub).hexdigest()[:8], e2e_sid_hash=sid_hash,
        e2e_encrypt=encrypt, e2e_decrypt=decrypt, e2e_generate_keypair=generate)


def _office_config():
    sys.path.insert(0, str(ROOT / ".claude" / "hooks"))
    import office_config as oc  # noqa: E402
    missing = [n for n in NAMES if not hasattr(oc, n)]
    if missing:
        sys.stderr.write("office_config.py 還沒有這些函式：" + ", ".join(missing) + "\n")
        sys.exit(3)
    return oc


CASES = [
    {"hook_event_name": "UserPromptSubmit", "session_id": "sess-ascii-001", "prompt": "hello world"},
    {"hook_event_name": "UserPromptSubmit", "session_id": "對話-中文-🙂",
     "prompt": "請幫我做端對端加密 🔐，含中文、emoji 👩‍💻 和換行\n第二行", "cwd": "/home/使用者/專案"},
    {"hook_event_name": "PreToolUse", "session_id": "sess-tool-002", "tool_name": "Bash",
     "tool_input": {"command": "echo '<script>alert(1)</script>' && ls -la"}, "agent_id": "a1", "agent_type": "cto"},
    {"hook_event_name": "Thinking", "session_id": "sess-think-003", "text": "x" * 5000},
    {"hook_event_name": "SessionEnd", "session_id": "sess-empty-004"},
]


def main():
    args = sys.argv[1:]
    use_ref = "--reference" in args
    args = [a for a in args if a != "--reference"]
    mode = args[0] if args else "vectors"
    req = json.loads(sys.stdin.read() or "{}")
    impl = _reference() if use_ref else _office_config()

    def pubkey():
        pub = impl.parse_e2e_pubkey(req.get("pubkey"))
        if not pub:
            sys.stderr.write("pubkey 不是有效的 AIO-PK1- 公鑰\n")
            sys.exit(2)
        return pub

    def encrypt(pub, sid, ts, pt):
        blob = impl.e2e_encrypt(pub, sid, ts, pt)
        if not isinstance(blob, str) or not blob:
            sys.stderr.write(f"e2e_encrypt 沒有回傳 blob（沒有 cryptography 套件？）：{blob!r}\n")
            sys.exit(4)
        return blob

    if mode == "vectors":
        pub = pubkey()
        out = []
        ts0 = int(req.get("ts0", 1765000000000))
        for i, obj in enumerate(CASES):
            sid = impl.e2e_sid_hash(pub, obj["session_id"])
            ts = ts0 + i
            pt = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            out.append({"session_id": obj["session_id"], "sid": sid, "ts": ts,
                        "plaintext": pt.decode("utf-8"), "blob": encrypt(pub, sid, ts, pt)})
        print(json.dumps({"reference": use_ref, "vectors": out}, ensure_ascii=False))
    elif mode == "encrypt":
        pub = pubkey()
        out = []
        for ev in req["events"]:
            sid = impl.e2e_sid_hash(pub, ev["session_id"])
            ts = int(ev["ts"])
            obj = dict(ev["obj"], session_id=ev["session_id"], ts=ts)
            pt = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            out.append({"ts": ts, "sid": sid, "blob": encrypt(pub, sid, ts, pt)})
        print(json.dumps({"reference": use_ref, "events": out}))
    elif mode == "decrypt":
        parsed = impl.parse_e2e_privkey(req.get("privkey"))
        res = []
        for it in req["items"]:
            pt = impl.e2e_decrypt(parsed[0], parsed[1], it["sid"], int(it["ts"]), it["blob"]) if parsed else None
            res.append(pt.decode("utf-8") if isinstance(pt, (bytes, bytearray)) else None)
        print(json.dumps({"reference": use_ref, "results": res}, ensure_ascii=False))
    elif mode == "parse":
        res = []
        for k in req["keys"]:
            if req.get("kind") == "priv":
                p = impl.parse_e2e_privkey(k)
                res.append(p[0].hex() + p[1].hex() if p else None)
            else:
                p = impl.parse_e2e_pubkey(k)
                res.append(p.hex() if p else None)
        print(json.dumps({"reference": use_ref, "results": res}))
    elif mode == "genkeys":
        priv, pub_s = impl.e2e_generate_keypair()
        pub = impl.parse_e2e_pubkey(pub_s)
        print(json.dumps({"reference": use_ref, "privkey": priv, "pubkey": pub_s, "fp": impl.e2e_fingerprint(pub)}))
    else:
        sys.stderr.write("unknown mode\n")
        sys.exit(2)


if __name__ == "__main__":
    main()

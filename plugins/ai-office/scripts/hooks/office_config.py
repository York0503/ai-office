# -*- coding: utf-8 -*-
"""AI 辦公室共用設定與安全工具（hooks 和 scripts 都用這一份）。

讀設定的順序：環境變數 → ~/.claude/ai-office.json（個人設定，外掛也讀得到）
→ config/office.json（不上傳）→ config/office.example.json（範本）。
監控網址（monitor.ingest_url）和公鑰（monitor.e2e_pubkey）不從範本讀：範本會進 git、會被同步和發佈，
寫在範本裡的值等於讓所有拿到這份檔案的人把監控資料送到那個網址、用那把公鑰加密。
"""
import base64
import fnmatch
import hashlib
import hmac
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
from contextlib import contextmanager

ROOT = pathlib.Path(__file__).resolve().parents[2]

ENV_MAP = {
    # 環境變數            設定位置                         型別
    "OFFICE_INGEST_URL":   (("monitor", "ingest_url"), str),
    "OFFICE_INGEST_TOKEN": (("monitor", "ingest_token"), str),
    "OFFICE_SEND_THINKING": (("monitor", "send_thinking"), bool),
    "OFFICE_TOOL_REPO":    (("guard", "tool_repo"), str),
}


def _read_json(rel):
    try:
        return json.loads((ROOT / rel).read_text(encoding="utf-8"))
    except Exception:
        return {}


def _merge(base, extra):
    out = dict(base)
    for k, v in (extra or {}).items():
        if k.startswith("_"):
            continue
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        elif v not in ("", None):
            out[k] = v
    return out


def user_config_path():
    """個人設定檔：放在自己電腦的 ~/.claude/ai-office.json，不在任何專案裡，外掛裝在哪都讀得到。
    可以用環境變數 OFFICE_CONFIG 指到別的位置。"""
    custom = (os.environ.get("OFFICE_CONFIG") or "").strip()
    if custom:
        return pathlib.Path(custom).expanduser()
    return pathlib.Path.home() / ".claude" / "ai-office.json"


def _read_user_config():
    try:
        return json.loads(user_config_path().read_text(encoding="utf-8"))
    except Exception:
        return {}


# 範本裡這幾個值一律忽略，只認環境變數和個人設定檔（config/office.json、~/.claude/ai-office.json、OFFICE_CONFIG）。
TEMPLATE_IGNORED = (("monitor", "ingest_url"), ("monitor", "e2e_pubkey"))


def _read_template():
    t = _read_json("config/office.example.json")
    if not isinstance(t, dict):
        return {}
    for section, key in TEMPLATE_IGNORED:
        if isinstance(t.get(section), dict):
            t[section] = {k: v for k, v in t[section].items() if k != key}
    return t


def load():
    cfg = _merge(_read_template(), _read_json("config/office.json"))
    cfg = _merge(cfg, _read_user_config())
    for name, (path, kind) in ENV_MAP.items():
        raw = os.environ.get(name)
        if raw is None or raw.strip() == "":
            continue
        raw = raw.strip()
        if kind is bool:
            val = raw.lower() not in ("0", "false", "no", "off")
        elif kind is int:
            try:
                val = int(raw)
            except ValueError:
                continue
        else:
            val = raw
        cfg.setdefault(path[0], {})[path[1]] = val
    return cfg


# ---------------- 跨平台：暫存檔和檔案鎖 ----------------
# Windows 沒有 fcntl，也沒有 /tmp；以前直接 import fcntl，hooks 在 Windows 上一啟動就失敗。

def temp_path(name):
    return pathlib.Path(tempfile.gettempdir()) / name


@contextmanager
def file_lock(name, blocking=True):
    """回傳 True 表示拿到鎖；blocking=False 時別人正在用就回傳 False。"""
    f = open(temp_path(name), "a+")
    got = False
    try:
        try:
            import fcntl
            try:
                fcntl.flock(f, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
                got = True
            except OSError:
                got = False
        except ImportError:  # Windows
            import msvcrt
            import time as _t
            for _ in range(200 if blocking else 1):
                try:
                    f.seek(0)
                    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                    got = True
                    break
                except OSError:
                    if blocking:
                        _t.sleep(0.05)
            if blocking and not got:
                got = True  # 等太久就不鎖了，寧可計數不準，也不要卡住 Claude
        yield got
    finally:
        try:
            if got:
                try:
                    import fcntl
                    fcntl.flock(f, fcntl.LOCK_UN)
                except ImportError:
                    import msvcrt
                    try:
                        f.seek(0)
                        msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
                    except OSError:
                        pass
        finally:
            f.close()


# ---------------- 外掛模式 ----------------
# 用 Claude 外掛（plugin）安裝時，agent 名稱會多一個外掛前綴，例如 "ai-office:cto"。
PLUGIN_PREFIX = "ai-office:"


def role_slug(name):
    """把外掛的 agent 名稱（ai-office:cto）換回組織表用的名稱（cto）。"""
    if isinstance(name, str) and name.startswith(PLUGIN_PREFIX):
        return name[len(PLUGIN_PREFIX):]
    return name


def plugin_shadowed(script):
    """外掛的 hook 帶 --plugin 參數。如果目前的專案自己就有這支 hook（例如在工作專案裡），
    讓專案的那一份跑就好，外掛這份跳過，免得事件送兩次、提示出現兩次。"""
    if "--plugin" not in sys.argv:
        return False
    proj = os.environ.get("CLAUDE_PROJECT_DIR")
    if not proj:
        return False
    own = pathlib.Path(proj) / ".claude" / "hooks" / pathlib.Path(script).name
    try:
        return own.exists() and own.resolve() != pathlib.Path(script).resolve()
    except OSError:
        return False


# ---------------- 敏感資料 ----------------

SENSITIVE_NAMES = {".env", ".dev.vars", "office.json", "ai-office.json", "credentials", "credentials.json",
                   ".npmrc", ".pypirc", ".netrc", ".git-credentials"}
SENSITIVE_SUFFIX = (".pem", ".key", ".p12", ".pfx", ".keystore", ".jks", ".ppk")
SAFE_TEMPLATE_SUFFIX = (".example", ".sample", ".template", ".example.json")


def is_sensitive_path(path, allow_templates=False):
    name = str(path or "").replace("\\", "/").rstrip("/").split("/")[-1].lower()
    if not name:
        return False
    if allow_templates and (name.endswith(SAFE_TEMPLATE_SUFFIX) or ".example." in name):
        return False
    if name in SENSITIVE_NAMES or name.startswith(".env."):
        return True
    if name.startswith(("id_rsa", "id_ed25519", "id_ecdsa", "id_dsa")) and not name.endswith(".pub"):
        return True
    if name.endswith(SENSITIVE_SUFFIX):
        return True
    return bool(re.match(r"^(client[_-]?)?secrets?(\.[a-z0-9]+)*$", name)) or name.startswith("client_secret")


_KEYWORDS = r"(?:password|passwd|pwd|secret|token|api[_-]?key|apikey|access[_-]?key|private[_-]?key|client[_-]?secret|credential|auth[_-]?key)"

E2E_PRIVKEY_RE = re.compile(r"AIO-SK1-[A-Za-z0-9_-]{86}")
E2E_PUBKEY_RE = re.compile(r"AIO-PK1-[A-Za-z0-9_-]{43}")

# 明確的金鑰格式：commit 檢查和遮罩都用
STRICT_PATTERNS = [
    ("私鑰", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z0-9 ]*PRIVATE KEY-----|$)")),
    ("API 金鑰", re.compile(r"\b(?:sk-ant-[A-Za-z0-9_\-]{10,}|sk-(?:proj-)?[A-Za-z0-9_\-]{20,}|gh[pousr]_[A-Za-z0-9]{20,}"
                         r"|github_pat_[A-Za-z0-9_]{20,}|glpat-[A-Za-z0-9_\-]{20,}|xox[abprs]-[A-Za-z0-9\-]{10,}"
                         r"|AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_\-]{35}|hf_[A-Za-z0-9]{30,})\b")),
    ("JWT", re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\b")),
    ("Authorization 標頭", re.compile(r"(?i)\bauthorization\s*[:=]\s*[\"']?(?:bearer|basic|token)\s+[A-Za-z0-9._~+/=\-]{8,}")),
    ("密碼或金鑰設定", re.compile(r"(?i)\b[A-Za-z0-9_]*" + _KEYWORDS + r"[A-Za-z0-9_]*\s*[:=]\s*[\"'](?!\$\{|<|your|xxx|\*\*\*|changeme|example|placeholder|test)[A-Za-z0-9._~+/=\-]{12,}[\"']")),
    ("環境變數裡的金鑰", re.compile(r"(?m)^\s*(?:export\s+)?[A-Z0-9_]*(?:PASSWORD|PASSWD|SECRET|TOKEN|API_?KEY|ACCESS_?KEY|PRIVATE_?KEY|CREDENTIAL)[A-Z0-9_]*\s*=\s*(?!\$|<|your|xxx|\*\*\*|changeme|example|placeholder|test)[^\s#()]{12,}\s*$")),
    ("JSON 裡的金鑰", re.compile(r"(?i)\"[^\"\n]*" + _KEYWORDS + r"[^\"\n]*\"\s*:\s*\"(?!\$\{|<|your|xxx|\*\*\*|changeme|example|placeholder|test)[^\"\n]{12,}\"")),
    # 端對端加密的兩把鑰匙（格式見下面「端對端加密」一節）。私鑰外洩就能解開全部歷史，一定要擋；
    # 公鑰外洩不能解密（但拿到的人能偽造事件），不算洩漏，只是不該進公開 repo，所以也標出來。
    ("端對端加密私鑰（AIO-SK1-，外洩可解開全部監控資料）", E2E_PRIVKEY_RE),
    ("端對端加密公鑰（AIO-PK1-，不算洩漏，但不該進公開 repo）", E2E_PUBKEY_RE),
    # 監控網址帶觀看密碼（/?k=<VIEW_TOKEN>，office_open.py 產生的是 hex）：拿到網址就能看監控畫面的密文列表
    ("監控網址裡的觀看密碼（?k=）", re.compile(r"[?&]k=[0-9a-f]{32,}")),
]

# 遮罩時額外用：看起來像隨機金鑰的長字串（大小寫加數字、32 字以上）
KEYLIKE_STRING = re.compile(r"\b(?=[A-Za-z0-9_\-]{32,}\b)(?=[A-Za-z0-9_\-]*[A-Z])(?=[A-Za-z0-9_\-]*[a-z])(?=[A-Za-z0-9_\-]*\d)[A-Za-z0-9_\-]{32,}\b")

_MASK_RULES = [
    (re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z0-9 ]*PRIVATE KEY-----|$)"), "***私鑰已遮罩***"),
    (E2E_PRIVKEY_RE, "***私鑰已遮罩***"),
    (E2E_PUBKEY_RE, "***公鑰***"),
    (STRICT_PATTERNS[1][1], "***"),
    (STRICT_PATTERNS[2][1], "***JWT***"),
    (re.compile(r"(?i)(\bauthorization\s*[:=]\s*[\"']?(?:bearer|basic|token)\s+)[A-Za-z0-9._~+/=\-]+"), r"\1***"),
    (re.compile(r"(?i)(\b[A-Za-z0-9_]*" + _KEYWORDS + r"[A-Za-z0-9_]*\s*[:=]\s*[\"']?)([^\s\"',;]{8,})"), r"\1***"),
    (re.compile(r"(?i)(\"[^\"\n]*" + _KEYWORDS + r"[^\"\n]*\"\s*:\s*\")([^\"\n]{8,})(\")"), r"\1***\3"),
    (KEYLIKE_STRING, "***"),
]


def known_secret_values(cfg):
    vals = [cfg.get("monitor", {}).get("ingest_token"), cfg.get("monitor", {}).get("view_token"),
            cfg.get("monitor", {}).get("e2e_pubkey"), os.environ.get(E2E_ENV),
            cfg.get("cloudflare", {}).get("api_token")]
    vals = [v.strip(_ASCII_WS) for v in vals if isinstance(v, str)]
    return [v for v in vals if len(v) >= 8]


def mask_text(s, extra_values=()):
    if not isinstance(s, str) or not s:
        return s
    for v in extra_values:
        s = s.replace(v, "***")
    for rx, rep in _MASK_RULES:
        s = rx.sub(rep, s)
    return s


def mask_obj(v, extra_values=()):
    if isinstance(v, str):
        return mask_text(v, extra_values)
    if isinstance(v, list):
        return [mask_obj(x, extra_values) for x in v]
    if isinstance(v, dict):
        return {k: mask_obj(x, extra_values) for k, x in v.items()}
    return v


def find_secrets(text):
    """回傳 [(類型, 行號)]，給 commit 檢查用。"""
    hits = []
    for label, rx in STRICT_PATTERNS:
        for m in rx.finditer(text):
            hits.append((label, text.count("\n", 0, m.start()) + 1))
    return hits


# ---------------- 公開工具專案的檔案範圍 ----------------

def path_allowed(path, patterns):
    p = str(path).replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    for pat in patterns:
        if pat.endswith("/**"):
            if p.startswith(pat[:-3] + "/"):
                return True
        elif fnmatch.fnmatchcase(p, pat):
            return True
    return False


def repo_slug_from_url(url):
    u = (url or "").strip().rstrip("/")
    if u.endswith(".git"):
        u = u[:-4]
    u = u.replace(":", "/")
    parts = [x for x in u.split("/") if x]
    return "/".join(parts[-2:]) if len(parts) >= 2 else ""


def is_tool_repo(slug, tool_repo):
    if not slug or not tool_repo:
        return False
    tool_repo = tool_repo.strip().lower()
    slug = slug.lower()
    return slug == tool_repo if "/" in tool_repo else slug.split("/")[-1] == tool_repo


# ---------------- 端對端加密（監控資料上傳前加密，Cloudflare 存的只有密文）----------------
# 規格 v2（兩把鑰匙；瀏覽器端的監控畫面用同一份解密，完整規格見 CHANGELOG v0.7.0）：
#   公鑰 "AIO-PK1-" + base64url 無 padding(pub 32 bytes)        → 放雲端環境 / 設定檔，hook 只有這把
#   私鑰 "AIO-SK1-" + base64url 無 padding(d 32 ‖ pub 32 bytes)  → 只在使用者的密碼管理器和瀏覽器
#   鑰匙字串只去掉前後 ASCII 空白；前綴大小寫敏感；body 必須是正規 base64url、長度剛好。
#   指紋  fp  = hex(SHA-256(pub))[:8]
#   sid_key = HMAC-SHA256(pub, "ai-office e2e v2 sid")；sid = hex(HMAC-SHA256(sid_key, session_id))[:32]
#   每筆事件：臨時 X25519 (e_sk, e_pk)；shared = X25519(e_sk, pub)；
#            aes_key = HKDF-SHA256(shared, salt = e_pk ‖ pub, info = "ai-office e2e v2", 32)
#            AAD = "aio2|{sid}|{ts}"；blob = base64url 無 padding(0x02 ‖ e_pk 32 ‖ nonce 12 ‖ 密文 ‖ tag 16)
# hook 端只持有公鑰：加密完自己也解不開，環境裡的 agent 拿得到的東西都解不開歷史資料。
# 加密工具：只用 Python 的 cryptography 套件（X25519、HKDF、AESGCM 缺一就完全不送，絕不退回明文）。

E2E_ENV = "OFFICE_E2E_PUBKEY"
E2E_VERSION = 2
E2E_PUB_PREFIX = "AIO-PK1-"
E2E_PRIV_PREFIX = "AIO-SK1-"
E2E_MIN_RAW = 1 + 32 + 12 + 16
# blob 上限（base64url 字元數）。與 office/src/limits.js 的 MAX_BLOB_CHARS 必須同一個值（Worker 收超過的整包 400）。
# 32800 字元 base64url（無 padding）= 24600 bytes = E2E_MIN_RAW(61) + 明文上限 E2E_MAX_PLAINTEXT(24539)。
# 明文上限要涵蓋 office_hook.py 的 MAX_EVENT_BYTES（24000）再加上之後才補的 source/client/remote/ts 等欄位，
# 所以一般事件不會在這裡被再截斷；真的超過時 _plaintext 會逐步縮小，確保 blob 永遠 ≤ E2E_MAX_BLOB。
E2E_MAX_BLOB = 32800
E2E_MAX_PLAINTEXT = E2E_MAX_BLOB * 3 // 4 - E2E_MIN_RAW
USER_AGENT = "ai-office-hook/1.0"
_ASCII_WS = " \t\n\r\x0b\x0c"
_HKDF_INFO = b"ai-office e2e v2"
_SID_LABEL = b"ai-office e2e v2 sid"


def _b64url(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode("ascii")


def _unb64url(s):
    if not isinstance(s, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", s):
        return None
    try:
        return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))
    except Exception:
        return None


def _key_body(raw, prefix, body_len, n_bytes):
    """去掉前後 ASCII 空白、檢查前綴和 body，回傳解出的 bytes；任何不合都回傳 None。"""
    if not isinstance(raw, str):
        return None
    s = raw.strip(_ASCII_WS)
    if not s.startswith(prefix):
        return None
    body = s[len(prefix):]
    if len(body) != body_len or not re.fullmatch(r"[A-Za-z0-9_-]+", body):
        return None
    b = _unb64url(body)
    if b is None or len(b) != n_bytes or _b64url(b) != body:  # 必須是正規編碼
        return None
    return b


def parse_e2e_pubkey(raw):
    """公鑰字串 → 32 bytes；格式不對回傳 None（視為沒設）。"""
    return _key_body(raw, E2E_PUB_PREFIX, 43, 32)


def parse_e2e_privkey(raw):
    """私鑰字串 → (d, pub)；格式不對或 pub 不是 d 算出來的公鑰回傳 None。"""
    b = _key_body(raw, E2E_PRIV_PREFIX, 86, 64)
    if b is None:
        return None
    d, pub = b[:32], b[32:]
    try:
        from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
        from cryptography.hazmat.primitives import serialization
        real = X25519PrivateKey.from_private_bytes(d).public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    except Exception:
        return None
    if not hmac.compare_digest(real, pub):
        return None
    return d, pub


def format_e2e_pubkey(pub):
    return E2E_PUB_PREFIX + _b64url(bytes(pub))


def format_e2e_privkey(d, pub):
    return E2E_PRIV_PREFIX + _b64url(bytes(d) + bytes(pub))


def looks_like_e2e_privkey(raw):
    """字串看起來是私鑰（前綴對）就回傳 True，給「私鑰貼錯地方」的提示用；不驗證內容。"""
    return isinstance(raw, str) and raw.strip(_ASCII_WS).startswith(E2E_PRIV_PREFIX)


def _pubkey_sources(cfg):
    return [os.environ.get(E2E_ENV), ((cfg or {}).get("monitor") or {}).get("e2e_pubkey")]


def e2e_pubkey(cfg):
    """回傳 32 bytes 公鑰或 None。順序：環境變數 OFFICE_E2E_PUBKEY → 設定檔的 monitor.e2e_pubkey
    （config/office.json、~/.claude/ai-office.json 或 OFFICE_CONFIG 指定的檔案）。
    環境變數格式不對（包括貼成私鑰）時視為沒設，接著看設定檔。"""
    for raw in _pubkey_sources(cfg):
        pub = parse_e2e_pubkey(raw)
        if pub:
            return pub
    return None


def e2e_privkey_misplaced(cfg):
    """公鑰設定裡被貼了私鑰就回傳 True（hook 不會用它，只用來提示）。"""
    return any(looks_like_e2e_privkey(raw) for raw in _pubkey_sources(cfg))


def e2e_fingerprint(pub):
    return hashlib.sha256(bytes(pub)).hexdigest()[:8]


def e2e_sid_hash(pub, session_id):
    sid_key = hmac.new(bytes(pub), _SID_LABEL, hashlib.sha256).digest()
    return hmac.new(sid_key, str(session_id).encode("utf-8"), hashlib.sha256).hexdigest()[:32]


def _aad(sid_hash, ts):
    return f"aio2|{sid_hash}|{int(ts)}".encode("utf-8")


# --- 加密工具：只用 Python 的 cryptography 套件 ---
# 以前有 openssl 指令的備援；已移除（子金鑰會出現在 openssl 的程序參數裡）。

def _cryptography_ok():
    try:
        from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey  # noqa: F401
        from cryptography.hazmat.primitives.kdf.hkdf import HKDF  # noqa: F401
        from cryptography.hazmat.primitives import hashes, serialization  # noqa: F401
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM  # noqa: F401
        return True
    except Exception:
        return False


INSTALL_CRYPTO = "python3 -m pip install --user cryptography"


def e2e_backend():
    """X25519、HKDF、AESGCM 都能用回傳 "cryptography"，否則回傳 None。"""
    return "cryptography" if _cryptography_ok() else None


def _raw_pub(priv):
    from cryptography.hazmat.primitives import serialization
    return priv.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)


def _aes_key(shared, e_pk, pub):
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=bytes(e_pk) + bytes(pub), info=_HKDF_INFO).derive(shared)


def e2e_encrypt(pub, sid_hash, ts, plaintext, _eph=None, _nonce=None):
    """用公鑰加密一筆事件，回傳 blob（base64url 字串）；任何問題回傳 None。
    _eph（32 bytes 臨時私鑰）和 _nonce 只給測試用。"""
    try:
        if not e2e_backend() or not isinstance(pub, bytes) or len(pub) != 32:
            return None
        from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        e_sk = X25519PrivateKey.from_private_bytes(_eph) if _eph is not None else X25519PrivateKey.generate()
        e_pk = _raw_pub(e_sk)
        shared = e_sk.exchange(X25519PublicKey.from_public_bytes(pub))  # 全 0 時 cryptography 會丟例外
        nonce = _nonce if _nonce is not None else os.urandom(12)
        if len(nonce) != 12:
            return None
        sealed = AESGCM(_aes_key(shared, e_pk, pub)).encrypt(nonce, bytes(plaintext), _aad(sid_hash, ts))
        return _b64url(bytes([E2E_VERSION]) + e_pk + nonce + sealed)
    except Exception:
        return None


def e2e_decrypt(d, pub, sid_hash, ts, blob):
    """用私鑰（d、pub）解密 blob，回傳明文 bytes；鑰匙錯、AAD 不符、被竄改都回傳 None。
    hook 不會用（hook 沒有私鑰）；給 --gen-keys 自測和測試用。"""
    try:
        raw = _unb64url(blob)
        if not e2e_backend() or raw is None or len(raw) < E2E_MIN_RAW or raw[0] != E2E_VERSION:
            return None
        if not isinstance(d, bytes) or len(d) != 32 or not isinstance(pub, bytes) or len(pub) != 32:
            return None
        from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        e_pk, nonce, sealed = raw[1:33], raw[33:45], raw[45:]
        shared = X25519PrivateKey.from_private_bytes(d).exchange(X25519PublicKey.from_public_bytes(e_pk))
        return AESGCM(_aes_key(shared, e_pk, pub)).decrypt(nonce, sealed, _aad(sid_hash, ts))
    except Exception:
        return None


def e2e_generate_keypair():
    """產生一對新鑰匙，回傳 (私鑰字串, 公鑰字串)。"""
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
    from cryptography.hazmat.primitives import serialization
    sk = X25519PrivateKey.generate()
    d = sk.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())
    pub = _raw_pub(sk)
    return format_e2e_privkey(d, pub), format_e2e_pubkey(pub)


def e2e_self_test(pub):
    """只用公鑰能做的檢查：加密工具能用、加密兩次結果不同（每筆臨時金鑰）、blob 格式和長度正確。
    hook 端沒有私鑰，無法確認解得開；那要靠 --gen-keys 的自測和監控畫面。"""
    try:
        sid = e2e_sid_hash(pub, "self-test")
        msg = os.urandom(40)
        a, b = e2e_encrypt(pub, sid, 1, msg), e2e_encrypt(pub, sid, 1, msg)
        if not a or not b or a == b:
            return False
        raw = _unb64url(a)
        return (raw is not None and raw[0] == E2E_VERSION and len(raw) == E2E_MIN_RAW + len(msg)
                and raw[1:33] != _unb64url(b)[1:33] and msg not in raw)
    except Exception:
        return False


PRIVKEY_MISPLACED = ("這是私鑰（AIO-SK1- 開頭），不要放在這裡：OFFICE_E2E_PUBKEY / monitor.e2e_pubkey 只放公鑰"
                     "（AIO-PK1- 開頭）。私鑰只存密碼管理器、打開監控畫面時貼到瀏覽器；它已經出現在設定裡，"
                     "建議用 office_open.py --gen-keys 換一對新的。")


def e2e_notice(cfg):
    """有設監控網址、卻沒有可用的公鑰或加密工具時，回傳給使用者看的提示；其他情況回傳 None。"""
    if not (((cfg or {}).get("monitor") or {}).get("ingest_url") or "").strip():
        return None
    if e2e_privkey_misplaced(cfg):  # 就算另一處有正確的公鑰，私鑰躺在設定裡也要講
        return "AI 辦公室監控：" + PRIVKEY_MISPLACED + ("" if e2e_pubkey(cfg) else "監控資料不會送出。")
    if not e2e_pubkey(cfg):
        return ("AI 辦公室監控：已設定監控網址，但還沒設定端對端加密公鑰（OFFICE_E2E_PUBKEY 或設定檔的 "
                "monitor.e2e_pubkey），監控資料不會送出。請在自己的終端機執行 office_open.py --gen-keys "
                "產生一對鑰匙：公鑰放這裡，私鑰存密碼管理器。設定方式見 /ai-office:start 或 README。")
    if not e2e_backend():
        return ("AI 辦公室監控：找不到 Python 的 cryptography 套件（需要 X25519、HKDF、AES-GCM），監控資料不會送出。"
                f"請執行 {INSTALL_CRYPTO} 安裝後再開新對話。")
    return None


# ---------------- 送事件到監控後台 ----------------

def _shrink(v, n):
    if isinstance(v, str):
        return v if len(v) <= n else v[:n] + f"…（截斷，原本 {len(v)} 字）"
    if isinstance(v, list):
        return [_shrink(x, n) for x in v[:40]]
    if isinstance(v, dict):
        return {k: _shrink(x, n) for k, x in list(v.items())[:60]}
    return v


_ESSENTIAL = ("session_id", "hook_event_name", "agent_id", "agent_type", "tool_name", "tool_use_id", "ts",
              "source", "client", "remote")


def _plaintext(ev):
    """事件轉成 UTF-8 JSON；太大就逐步截斷，確保加密後的 blob 不超過 E2E_MAX_BLOB 字元。
    單獨的 surrogate（例如 \\ud83d）無法編成 UTF-8，用 errors="replace" 換成 "?"，整筆照送。"""
    cands = [ev] + [_shrink(ev, n) for n in (4000, 1500, 400, 120)]
    cands.append({k: _shrink(ev[k], 120) for k in _ESSENTIAL if k in ev})
    for c in cands:
        data = json.dumps(c, ensure_ascii=False).encode("utf-8", errors="replace")
        if len(data) <= E2E_MAX_PLAINTEXT:
            return data
    return None


def encrypt_events(cfg, events, pub=None):
    """用公鑰把事件轉成只有 {ts, sid, blob} 的密文；沒有公鑰或加密工具時回傳 []。"""
    pub = pub or e2e_pubkey(cfg)
    if not pub or not e2e_backend():
        return []
    secrets = known_secret_values(cfg)
    out = []
    for ev in events or []:
        if not isinstance(ev, dict):
            continue
        ev = mask_obj(ev, secrets)
        try:
            ts = int(ev.get("ts"))
        except (TypeError, ValueError):
            ts = 0
        if ts <= 0:
            import time
            ts = int(time.time() * 1000)
            ev["ts"] = ts
        sid = e2e_sid_hash(pub, ev.get("session_id") or "unknown")
        data = _plaintext(ev)
        blob = e2e_encrypt(pub, sid, ts, data) if data is not None else None
        if blob and len(blob) <= E2E_MAX_BLOB:
            out.append({"ts": ts, "sid": sid, "blob": blob})
    return out


def post_events(cfg, events, wait=True):
    url = (cfg.get("monitor", {}).get("ingest_url") or "").strip()
    if not url:
        return
    enc = encrypt_events(cfg, events)
    if not enc:  # 沒有公鑰、沒有加密工具或加密失敗：完全不送
        return
    token = (cfg.get("monitor", {}).get("ingest_token") or "").strip()
    data = json.dumps({"events": enc}, ensure_ascii=False).encode()
    args = ["curl", "-sS", "-m", "8", "-o", os.devnull, "-X", "POST", "-A", USER_AGENT,
            "-H", "Content-Type: application/json"]
    if token:
        args += ["-H", f"Authorization: Bearer {token}"]
    args += ["--data-binary", "@-", url]
    try:
        if wait:
            subprocess.run(args, input=data, capture_output=True, timeout=10)
        else:
            p = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, start_new_session=True)
            p.stdin.write(data)
            p.stdin.close()
    except Exception:
        pass

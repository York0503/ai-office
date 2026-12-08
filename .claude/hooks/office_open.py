#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""AI 辦公室：打開監控畫面（/ai-office:start 技能用）。

  office_open.py                      檢查設定和連線，用瀏覽器打開監控畫面
  office_open.py --no-open            只檢查，不開瀏覽器
  office_open.py --setup --url 網址   寫入個人設定檔 ~/.claude/ai-office.json 後再檢查
                                      兩個密碼用環境變數 OFFICE_SETUP_INGEST、OFFICE_SETUP_VIEW 傳入，
                                      端對端加密公鑰用 OFFICE_SETUP_E2E 傳入（選填，只收公鑰），
                                      不要放在指令參數裡（會留在紀錄裡）
  office_open.py --gen-keys           產生一對端對端加密鑰匙（公鑰 + 私鑰）並印出來，不寫任何檔案。
                                      請使用者自己在終端機執行；Claude 不要代跑（私鑰會留在對話紀錄裡）。

第一行輸出是結果代碼，給 Claude 判斷下一步：
  OK、NOT_CONFIGURED、NO_KEY（沒設端對端加密公鑰）、NO_CRYPTO（沒有 Python 的 cryptography 套件）、
  UNREACHABLE、REJECTED、SETUP_ERROR；--gen-keys 是 KEYS（成功）或 NO_CRYPTO / KEYGEN_ERROR。
除了 --gen-keys 之外，密碼和鑰匙都不會印出來。
"""
import argparse
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import webbrowser

sys.dont_write_bytecode = True
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import office_config as oc  # noqa: E402

try:  # Windows 的主控台預設不是 UTF-8，中文會印成亂碼或直接出錯
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass


def base_url(url):
    u = (url or "").strip().rstrip("/")
    if u.endswith("/ingest"):
        u = u[: -len("/ingest")]
    return u


def setup(url):
    ingest = (os.environ.get("OFFICE_SETUP_INGEST") or "").strip()
    view = (os.environ.get("OFFICE_SETUP_VIEW") or "").strip()
    base = base_url(url)
    if not base.startswith("https://") and not base.startswith("http://localhost") and not base.startswith("http://127.0.0.1"):
        print("SETUP_ERROR\n網址要是 https:// 開頭，例如 https://ai-office.你的子網域.workers.dev")
        return False
    if not ingest:
        print("SETUP_ERROR\n缺少 INGEST_TOKEN：請用環境變數 OFFICE_SETUP_INGEST 傳入。")
        return False
    path = oc.user_config_path()
    try:
        current = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        current = {}
    mon = current.setdefault("monitor", {})
    mon["ingest_url"] = base + "/ingest"
    mon["ingest_token"] = ingest
    if view:
        mon["view_token"] = view
    e2e = (os.environ.get("OFFICE_SETUP_E2E") or "").strip(" \t\n\r\x0b\x0c")
    if e2e:
        if oc.looks_like_e2e_privkey(e2e):
            print("SETUP_ERROR\n" + oc.PRIVKEY_MISPLACED + "\nOFFICE_SETUP_E2E 只收公鑰，設定檔沒有寫入。")
            return False
        if not oc.parse_e2e_pubkey(e2e):
            print("SETUP_ERROR\n端對端加密公鑰格式不對：要是 AIO-PK1- 開頭、後面 43 個字元，"
                  "用 office_open.py --gen-keys 產生。設定檔沒有寫入。")
            return False
        mon["e2e_pubkey"] = e2e
    path.parent.mkdir(parents=True, exist_ok=True)
    write_private(path, json.dumps(current, ensure_ascii=False, indent=2) + "\n")
    return True


def write_private(path, text):
    """寫入只有自己能讀的檔案（0600）。新檔一建立就是 0600（不會有一瞬間是別人可讀的）；
    已經存在的檔案 os.open 不會改權限，所以寫之前先 chmod 成 0600。Windows 不支援 Unix 權限，chmod 失敗就略過。"""
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


KEY_HELP = ("監控資料上傳前會在本機用公鑰加密，存到 Cloudflare 的只有密文；沒有公鑰就完全不送。\n"
            "端對端加密用兩把鑰匙，請使用者自己在終端機產生（Claude 不要代跑，私鑰會留在對話紀錄裡）：\n"
            "  python3 {script} --gen-keys\n"
            "- 公鑰（AIO-PK1- 開頭）：放雲端環境或設定檔，擇一：環境變數 OFFICE_E2E_PUBKEY，"
            "或個人設定檔 {path} 的 monitor 裡加 \"e2e_pubkey\"（也可以用 OFFICE_SETUP_E2E 傳給 --setup）。\n"
            "- 私鑰（AIO-SK1- 開頭）：存密碼管理器，打開監控畫面時貼到瀏覽器解密；"
            "絕不放進雲端環境、GitHub、Cloudflare、設定檔或任何專案檔案（包括 .claude/settings*.json）。")


def key_help():
    return KEY_HELP.format(script=pathlib.Path(__file__).resolve(), path=oc.user_config_path())


def local_check(cfg):
    """先在本機確認金鑰和加密工具，回傳 (代碼, 說明)；沒問題回傳 ("", "")。"""
    pub = oc.e2e_pubkey(cfg)
    if not pub:
        if oc.e2e_privkey_misplaced(cfg):
            return "NO_KEY", oc.PRIVKEY_MISPLACED + "\n" + key_help()
        return "NO_KEY", "還沒設定端對端加密公鑰。\n" + key_help()
    backend = oc.e2e_backend()
    if not backend:
        return "NO_CRYPTO", ("找不到加密工具：需要 Python 的 cryptography 套件（X25519、HKDF、AES-GCM），監控資料不會送出。\n"
                             f"安裝指令：{oc.INSTALL_CRYPTO}")
    if not oc.e2e_self_test(pub):
        return "NO_CRYPTO", ("加密工具（cryptography）自我測試失敗，監控資料不會送出。\n"
                             f"可以試著重新安裝：{oc.INSTALL_CRYPTO}")
    return "", ""


def gen_keys():
    """產生一對鑰匙、自測（公鑰加密 → 私鑰解密）後印出來。只印到終端機，不寫任何檔案。"""
    if not oc.e2e_backend():
        print("NO_CRYPTO\n找不到加密工具：需要 Python 的 cryptography 套件（X25519、HKDF、AES-GCM）。\n"
              f"安裝指令：{oc.INSTALL_CRYPTO}")
        return 1
    try:
        priv, pubkey = oc.e2e_generate_keypair()
        parsed = oc.parse_e2e_privkey(priv)
        pub = oc.parse_e2e_pubkey(pubkey)
        ok = bool(parsed) and pub is not None and parsed[1] == pub
        if ok:
            sid = oc.e2e_sid_hash(pub, "gen-keys-self-test")
            msg = os.urandom(48)
            blob = oc.e2e_encrypt(pub, sid, 1, msg)
            ok = bool(blob) and oc.e2e_decrypt(parsed[0], pub, sid, 1, blob) == msg \
                and oc.e2e_decrypt(parsed[0], pub, sid, 2, blob) is None
    except Exception:
        ok = False
    if not ok:
        print("KEYGEN_ERROR\n鑰匙產生後自我測試失敗，沒有印出任何鑰匙。"
              f"可以試著重新安裝 cryptography：{oc.INSTALL_CRYPTO}")
        return 1
    print("KEYS")
    print("已產生一對端對端加密鑰匙（自我測試通過：公鑰加密的資料，私鑰解得開）。這兩把鑰匙沒有寫進任何檔案。")
    print()
    print("[公鑰] 放雲端環境 / 設定檔：環境變數 OFFICE_E2E_PUBKEY 或個人設定檔的 monitor.e2e_pubkey")
    print(pubkey)
    print()
    print("[私鑰] 存密碼管理器、打開監控畫面時貼上；絕不放進雲端環境、repo 或任何檔案")
    print(priv)
    print()
    print(f"[指紋] {oc.e2e_fingerprint(pub)}（監控畫面會顯示同一個指紋，用來確認是同一對鑰匙）")
    print()
    print("私鑰遺失就解不開資料，只能重新產生一對；舊資料用新私鑰也解不開。")
    return 0


USER_AGENT = oc.USER_AGENT


def _explain(status, body, proxy_error=""):
    if status == 200:
        return "OK", ""
    if status == 401:
        return "REJECTED", "後台拒絕了密碼：INGEST_TOKEN 跟部署時設定的不一樣。"
    if status == 400:
        return "UNREACHABLE", "後台拒收（HTTP 400）：後台版本可能太舊或太新，跟這版 hooks 的格式對不上。"
    if status == 403 and proxy_error:
        return "UNREACHABLE", f"連線被雲端環境的網路設定擋下（{proxy_error}）：要在環境的網路設定放行監控網址。"
    if status == 403:
        return "UNREACHABLE", "監控後台回 HTTP 403" + (f"：{body[:120]}" if body else "") + "。"
    return "UNREACHABLE", f"監控後台回 HTTP {status}"


def _check_with_curl(url, token):
    """跟 hooks 送事件一樣用 curl，確保檢查結果跟實際送事件的路徑一致。
    密碼放在暫存檔用 -H @檔案 傳，不出現在指令列上。"""
    hdr = None
    try:
        fd, hdr = tempfile.mkstemp(prefix="ai-office-h-")
        with os.fdopen(fd, "w") as f:
            f.write("Content-Type: application/json\n")
            if token:
                f.write(f"Authorization: Bearer {token}\n")
        r = subprocess.run(["curl", "-sS", "-m", "10", "-A", USER_AGENT, "-X", "POST", "-H", f"@{hdr}",
                            "--data-binary", '{"events":[]}', "-D", "-", "-w", "\n%{http_code}", url],
                           capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        return None
    finally:
        if hdr:
            try:
                os.unlink(hdr)
            except OSError:
                pass
    out = r.stdout.rsplit("\n", 1)
    if len(out) != 2 or not out[1].strip().isdigit() or out[1].strip() == "000":
        err = (r.stderr or "").strip().splitlines()
        return "UNREACHABLE", "連不上監控後台" + (f"（{err[-1][:120]}）" if err else "") + "：檢查網址和網路。"
    status = int(out[1].strip())
    head_body = out[0]
    proxy_error = ""
    for line in head_body.splitlines():
        if line.lower().startswith("x-proxy-error:"):
            proxy_error = line.split(":", 1)[1].strip()
    body = head_body.split("\r\n\r\n")[-1].strip()
    return _explain(status, body, proxy_error)


def _check_with_urllib(url, token):
    # 一定要自己設 User-Agent：Cloudflare 會擋 Python 預設的 "Python-urllib"，回 403
    req = urllib.request.Request(url, data=b'{"events":[]}', method="POST",
                                 headers={"Content-Type": "application/json", "User-Agent": oc.USER_AGENT})
    if token:
        req.add_header("Authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return _explain(r.status, "")
    except urllib.error.HTTPError as e:
        try:
            body = e.read().decode("utf-8", "replace").strip()
        except Exception:
            body = ""
        return _explain(e.code, body, e.headers.get("X-Proxy-Error", "") if e.headers else "")
    except Exception as e:
        return "UNREACHABLE", f"連不上監控後台（{type(e).__name__}）：檢查網址和網路。"


def check(cfg):
    """回傳 (代碼, 說明)。送一包空的事件，只驗證網址和密碼，不會在畫面上多出假的對話。
    設定可以來自環境變數 OFFICE_INGEST_URL / OFFICE_INGEST_TOKEN（雲端環境）或 ~/.claude/ai-office.json。"""
    mon = cfg.get("monitor", {})
    url = (mon.get("ingest_url") or "").strip()
    token = (mon.get("ingest_token") or "").strip()
    if shutil.which("curl"):
        res = _check_with_curl(url, token)
        if res:
            return res
    return _check_with_urllib(url, token)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--setup", action="store_true")
    ap.add_argument("--url", default="")
    ap.add_argument("--no-open", action="store_true")
    ap.add_argument("--gen-keys", action="store_true")
    a = ap.parse_args()

    if a.gen_keys:
        return gen_keys()

    if a.setup and not setup(a.url):
        return 1

    cfg = oc.load()
    mon = cfg.get("monitor", {})
    if not (mon.get("ingest_url") or "").strip():
        print("NOT_CONFIGURED")
        print(f"還沒設定監控網址。個人設定檔位置：{oc.user_config_path()}")
        return 0

    code, why = local_check(cfg)
    if not code:
        code, why = check(cfg)
    base = base_url(mon.get("ingest_url"))
    view = (mon.get("view_token") or "").strip()
    print(code)
    if why:
        print(why)
    if code != "NO_KEY" and oc.e2e_privkey_misplaced(cfg):
        print("注意：" + oc.PRIVKEY_MISPLACED)
    if code != "OK":
        return 0

    print(f"監控畫面：{base}/（停在「總覽」可以一次看所有對話）")
    if not view:
        print("設定檔裡沒有 view_token，第一次打開畫面時要輸入觀看密碼。")
    opened = False
    if not a.no_open and not os.environ.get("CLAUDE_CODE_REMOTE"):
        try:
            opened = webbrowser.open(f"{base}/?k={view}" if view else base + "/")
        except Exception:
            opened = False
    if opened:
        print("已用瀏覽器打開監控畫面。")
    else:
        print("這裡沒有瀏覽器可以自動打開（雲端環境），請在你自己的電腦或手機瀏覽器打開上面的網址，第一次輸入觀看密碼（VIEW_TOKEN）。")
    return 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""AI 辦公室：打開監控畫面（/ai-office:start 技能用）。

  office_open.py                      檢查設定和連線，用瀏覽器打開監控畫面
  office_open.py --no-open            只檢查，不開瀏覽器
  office_open.py --setup --url 網址   寫入個人設定檔 ~/.claude/ai-office.json 後再檢查
                                      兩個密碼用環境變數 OFFICE_SETUP_INGEST、OFFICE_SETUP_VIEW 傳入，
                                      不要放在指令參數裡（會留在紀錄裡）

第一行輸出是結果代碼，給 Claude 判斷下一步：OK、NOT_CONFIGURED、UNREACHABLE、REJECTED、SETUP_ERROR。
密碼不會印出來。
"""
import argparse
import json
import os
import pathlib
import sys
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
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(current, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return True


def check(cfg):
    """回傳 (代碼, 說明)。送一包空的事件，只驗證網址和密碼，不會在畫面上多出假的對話。"""
    mon = cfg.get("monitor", {})
    url = (mon.get("ingest_url") or "").strip()
    token = (mon.get("ingest_token") or "").strip()
    req = urllib.request.Request(url, data=b'{"events":[]}', method="POST",
                                 headers={"Content-Type": "application/json"})
    if token:
        req.add_header("Authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return ("OK", "") if r.status == 200 else ("UNREACHABLE", f"後台回 HTTP {r.status}")
    except urllib.error.HTTPError as e:
        if e.code == 401:
            return "REJECTED", "後台拒絕了密碼：INGEST_TOKEN 跟部署時設定的不一樣。"
        if e.code == 403:
            return "UNREACHABLE", "連線被擋（HTTP 403）：如果是在雲端環境，網路設定要放行監控網址。"
        return "UNREACHABLE", f"後台回 HTTP {e.code}"
    except Exception as e:
        return "UNREACHABLE", f"連不上監控後台（{type(e).__name__}）：檢查網址和網路。"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--setup", action="store_true")
    ap.add_argument("--url", default="")
    ap.add_argument("--no-open", action="store_true")
    a = ap.parse_args()

    if a.setup and not setup(a.url):
        return 1

    cfg = oc.load()
    mon = cfg.get("monitor", {})
    if not (mon.get("ingest_url") or "").strip():
        print("NOT_CONFIGURED")
        print(f"還沒設定監控網址。個人設定檔位置：{oc.user_config_path()}")
        return 0

    code, why = check(cfg)
    base = base_url(mon.get("ingest_url"))
    view = (mon.get("view_token") or "").strip()
    print(code)
    if why:
        print(why)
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
        print("瀏覽器沒有自動打開（雲端環境或沒有瀏覽器），請自己打開上面的網址。")
    return 0


if __name__ == "__main__":
    sys.exit(main())

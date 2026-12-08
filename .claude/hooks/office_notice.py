#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""AI 辦公室：對話開始時，如果有設監控網址卻沒設端對端加密公鑰（或沒有加密工具、
或把私鑰誤貼進公鑰設定），提示一次。

同步、很快就結束（只讀設定，不連網路）。office_hook.py 是 async 的，它的輸出使用者看不到，
所以提示要靠這支：用 JSON 的 systemMessage 顯示給使用者，additionalContext 讓 Claude 也知道。
任何錯誤都安靜跳過（exit 0、不輸出），不影響工作。
"""
import json
import pathlib
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))


def main():
    import office_config as oc
    if oc.plugin_shadowed(__file__):
        return
    try:
        raw = sys.stdin.read()
        inp = json.loads(raw) if raw.strip() else {}
    except Exception:
        inp = {}
    if inp.get("source") == "compact":  # 壓縮對話不算新對話，不再提示
        return
    msg = oc.e2e_notice(oc.load())
    if not msg:
        return
    print(json.dumps({"systemMessage": msg,
                      "hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": msg}},
                     ensure_ascii=True))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass
    sys.exit(0)

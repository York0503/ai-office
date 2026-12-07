#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""產生 Claude 外掛資料夾 plugins/ai-office/（Claude App、Cowork、Claude Code 都能裝）。

  python3 scripts/build_plugin.py          重新產生
  python3 scripts/build_plugin.py --check  只檢查有沒有跟來源對齊，沒對齊以 1 結束（CI 用）

外掛裡的檔案全部從專案本身複製過來，不要直接改 plugins/ai-office/ 裡的東西：
  .claude/agents/*.md                 → agents/
  .claude/hooks/{office_hook,dispatch_guard,office_config}.py → scripts/hooks/
  CLAUDE.md                           → skills/boss/references/office-rules.md
  config/office.example.json、office/src/roster.json、LICENSE → 同樣路徑（hooks 要讀）
Claude App 只接受自成一包的外掛：要有 .claude-plugin/plugin.json，元件放在標準位置，不能指到外掛資料夾外面。
"""
import json
import pathlib
import shutil
import sys
import tempfile
import filecmp

ROOT = pathlib.Path(__file__).resolve().parents[1]
OUT = ROOT / "plugins" / "ai-office"
NAME = "ai-office"
VERSION = "0.4.1"
HOOK_SCRIPTS = ("office_hook.py", "dispatch_guard.py", "office_config.py")

MANIFEST = {
    "name": NAME,
    "displayName": "AI Office",
    "version": VERSION,
    "description": "AI 辦公室：專案經理、7 個部門主管、5 個組長、31 個員工的 subagents；hook 強制派工階層和每輪上限，並可把事件送到你自己的 Cloudflare 監控後台。",
    "author": {"name": "York0503"},
    "repository": "https://github.com/York0503/ai-office-work",
    "license": "MIT",
    "keywords": ["agents", "subagents", "team", "dashboard"],
}

SKILL = """---
name: boss
description: 用 AI 辦公室的方式接下工作：你當「老闆」，判斷規模，派專案經理和 7 個部門主管分工，最後交付成果。使用者說「交給 AI 辦公室」「叫公司做」「派部門」或要你用老闆身分分派大工作時使用。
---

# AI 辦公室：你是「老闆」

先讀 `${CLAUDE_SKILL_DIR}/references/office-rules.md`，照裡面的性格、組織、判斷規模、完整流程和規矩工作。

用外掛安裝時，每個角色的名稱前面都多了 `ai-office:`。派工時 `subagent_type` 要寫完整名稱，例如：

- 專案經理：`ai-office:project-manager`
- 產品總監：`ai-office:product-director`
- 設計總監：`ai-office:design-director`
- 技術長：`ai-office:cto`
- AI 長：`ai-office:chief-ai-officer`
- 平台主管：`ai-office:platform-director`
- 品保經理：`ai-office:qa-manager`
- 內容總監：`ai-office:content-director`

主管和組長往下派人時也一樣加 `ai-office:` 前綴。階層和每輪派工上限由外掛的 hook 照常檢查。
"""

README = """# AI Office 外掛

這個資料夾是由 `scripts/build_plugin.py` 產生的，請不要直接修改；改專案裡的來源檔案後重新執行那支腳本。

AI 辦公室是一間由 Claude subagents 組成的軟體公司：專案經理、7 個部門主管、5 個組長和 31 個員工，每個角色都有自己的性格和職責。安裝後用 `/ai-office:boss` 讓 Claude 當老闆，判斷規模、分派部門、最後交付成果。

外掛的 hooks 會強制派工階層（主管只能派自己的部屬）和每輪派工上限。如果設定了環境變數 `OFFICE_INGEST_URL` 和 `OFFICE_INGEST_TOKEN`，hooks 也會把每個動作送到你自己的 Cloudflare 監控後台，送出前會遮罩看起來像金鑰的字串；沒設定就不會送出任何資料。

Agents 和 hooks 在 Cowork 和 Claude Code 裡會載入；一般聊天只會用到 skill。

## English

AI Office is a software company made of Claude subagents: a project manager, 7 department heads, 5 team leads and 31 staff, each with its own role and personality. Run `/ai-office:boss` and Claude acts as the boss: it sizes up your request, dispatches the right departments and delivers the result. Hooks enforce the chain of command and a per-round dispatch cap. If you set `OFFICE_INGEST_URL` and `OFFICE_INGEST_TOKEN`, the hooks also send each action, with key-like strings masked, to your own Cloudflare dashboard; otherwise nothing is sent. Agent prompts are in Traditional Chinese.

Install in Claude Code:

```
/plugin install ai-office --marketplace York0503/ai-office-work
```

In the Claude app, add the marketplace `York0503/ai-office-work` under Customize > Plugins, then install AI Office.
"""


def hooks_json():
    def cmd(script, **extra):
        d = {"type": "command",
             "command": f'python3 "${{CLAUDE_PLUGIN_ROOT}}/scripts/hooks/{script}" --plugin'}
        d.update(extra)
        return d
    office = {"hooks": [cmd("office_hook.py", **{"async": True})]}
    events = ["SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse", "PostToolUseFailure",
              "SubagentStart", "SubagentStop", "Notification", "Stop", "StopFailure",
              "TaskCreated", "TaskCompleted", "PreCompact", "SessionEnd"]
    h = {ev: [office] for ev in events}
    h["UserPromptSubmit"] = [{"hooks": [cmd("dispatch_guard.py", timeout=10)]}, office]
    h["PreToolUse"] = [{"matcher": "Agent|Task", "hooks": [cmd("dispatch_guard.py", timeout=10)]}, office]
    return {"hooks": h}


def dump(obj):
    return json.dumps(obj, ensure_ascii=False, indent=2) + "\n"


def build(dest):
    (dest / ".claude-plugin").mkdir(parents=True)
    (dest / ".claude-plugin" / "plugin.json").write_text(dump(MANIFEST), encoding="utf-8")
    (dest / "README.md").write_text(README, encoding="utf-8")
    shutil.copy2(ROOT / "LICENSE", dest / "LICENSE")
    (dest / "agents").mkdir()
    for f in sorted((ROOT / ".claude" / "agents").glob("*.md")):
        shutil.copy2(f, dest / "agents" / f.name)
    (dest / "skills" / "boss" / "references").mkdir(parents=True)
    (dest / "skills" / "boss" / "SKILL.md").write_text(SKILL, encoding="utf-8")
    shutil.copy2(ROOT / "CLAUDE.md", dest / "skills" / "boss" / "references" / "office-rules.md")
    (dest / "hooks").mkdir()
    (dest / "hooks" / "hooks.json").write_text(dump(hooks_json()), encoding="utf-8")
    (dest / "scripts" / "hooks").mkdir(parents=True)
    for name in HOOK_SCRIPTS:
        shutil.copy2(ROOT / ".claude" / "hooks" / name, dest / "scripts" / "hooks" / name)
    # office_config.py 從自己往上兩層找這兩個檔案
    for rel in ("config/office.example.json", "office/src/roster.json"):
        (dest / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / rel, dest / rel)


def same_tree(a, b):
    cmp = filecmp.dircmp(a, b)
    if cmp.left_only or cmp.right_only or cmp.funny_files:
        return False
    _, mismatch, errors = filecmp.cmpfiles(a, b, cmp.common_files, shallow=False)
    if mismatch or errors:
        return False
    return all(same_tree(a / d, b / d) for d in cmp.common_dirs)


def main():
    with tempfile.TemporaryDirectory() as tmp:
        fresh = pathlib.Path(tmp) / NAME
        build(fresh)
        if "--check" in sys.argv:
            if OUT.exists() and same_tree(fresh, OUT):
                print("✓ plugins/ai-office 跟來源一致")
                return 0
            print("⛔ plugins/ai-office 跟來源不一致，請執行 python3 scripts/build_plugin.py 後一起 commit")
            return 1
        if OUT.exists():
            shutil.rmtree(OUT)
        shutil.copytree(fresh, OUT)
    print(f"✓ 已產生 {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

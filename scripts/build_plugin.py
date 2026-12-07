#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""產生 Claude 外掛資料夾 plugins/ai-office/（Claude App、Cowork、Claude Code 都能裝）。

  python3 scripts/build_plugin.py          重新產生
  python3 scripts/build_plugin.py --check  只檢查有沒有跟來源對齊，沒對齊以 1 結束（CI 用）

外掛裡的檔案全部從專案本身複製過來，不要直接改 plugins/ai-office/ 裡的東西：
  .claude/agents/*.md                 → agents/
  .claude/hooks/{office_hook,dispatch_guard,office_config,office_open}.py → scripts/hooks/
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
VERSION = "0.6.1"
HOOK_SCRIPTS = ("office_hook.py", "dispatch_guard.py", "office_config.py", "office_open.py")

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

MONITOR_SKILL = """---
name: ai-office-start
description: 打開 AI 辦公室的監控畫面，讓使用者在另一個視窗即時看到這個對話和其他對話裡所有 agent 在做什麼（包含第三方外掛和內建的 agent）。使用者說「打開監控」「叫出監控畫面」「我要看 agent」或輸入 /ai-office-start 時使用。第一次用、還沒設定時，帶使用者完成設定。
---

# 打開 AI 辦公室監控畫面

執行（Windows 上沒有 `python3` 就改用 `python`）：

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/hooks/office_open.py"
```

照輸出的結果做：

- **`OK`**：監控後台連得上，腳本已經試著用瀏覽器打開監控畫面。告訴使用者：畫面停在「總覽」就能一次看到所有對話；之後在這個對話交代任何事、用任何技能或外掛，agent 都會出現在畫面上（不在組織表裡的會標成「外包」）。如果腳本說瀏覽器沒打開，就把它印出的網址給使用者，第一次打開要輸入觀看密碼（VIEW_TOKEN）。
- **`NOT_CONFIGURED`**：還沒設定。用按鈕問使用者要不要現在設定。要的話，請使用者提供監控網址（`https://ai-office.子網域.workers.dev`）、INGEST_TOKEN 和 VIEW_TOKEN，再執行
  `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/hooks/office_open.py" --setup --url 網址`，
  兩個密碼不要放在指令參數裡，改用環境變數 `OFFICE_SETUP_INGEST`、`OFFICE_SETUP_VIEW` 傳進去。腳本會寫好 `~/.claude/ai-office.json`（只在使用者自己電腦上）並測試連線。不要把密碼印出來或寫進任何專案檔案。
- **`UNREACHABLE`** 或 **`REJECTED`**：照腳本印出的原因告訴使用者。`REJECTED` 通常是 INGEST_TOKEN 不對；`UNREACHABLE` 可能是沒網路，或是在雲端環境裡、網路設定沒放行監控網址。

限制要老實說：一般 Chat 分頁沒有 hooks，看不到；Code 分頁、Claude Code 和 Cowork 才看得到。外掛剛裝好時，hooks 要在**新開的對話**才會載入；設定檔每次都會重新讀，寫好之後馬上生效。
"""

README = """# AI Office 外掛

這個資料夾是由 `scripts/build_plugin.py` 產生的，請不要直接修改；改專案裡的來源檔案後重新執行那支腳本。

AI 辦公室是一間由 Claude subagents 組成的軟體公司：專案經理、7 個部門主管、5 個組長和 31 個員工，每個角色都有自己的性格和職責。安裝後用 `/ai-office:boss` 讓 Claude 當老闆，判斷規模、分派部門、最後交付成果。

外掛的 hooks 會強制派工階層（主管只能派自己的部屬）和每輪派工上限。如果在自己電腦建立 `~/.claude/ai-office.json` 填上監控網址和密碼（或設定環境變數 `OFFICE_INGEST_URL`、`OFFICE_INGEST_TOKEN`），hooks 也會把每個動作送到你自己的 Cloudflare 監控後台，送出前會遮罩看起來像金鑰的字串；沒設定就不會送出任何資料。

`~/.claude/ai-office.json` 的內容：

```json
{"monitor": {"ingest_url": "https://ai-office.你的子網域.workers.dev/ingest", "ingest_token": "<你的 INGEST_TOKEN>"}}
```

設定好之後，在另一個瀏覽器視窗打開監控畫面的「總覽」，就能一次看到所有對話裡哪些 agent 在做什麼，不用一個一個點開。

Agents 和 hooks 在 Cowork 和 Claude Code 裡會載入；一般聊天只會用到 skill。

## English

AI Office is a software company made of Claude subagents: a project manager, 7 department heads, 5 team leads and 31 staff, each with its own role and personality. Run `/ai-office:boss` and Claude acts as the boss: it sizes up your request, dispatches the right departments and delivers the result. Hooks enforce the chain of command and a per-round dispatch cap. If you create `~/.claude/ai-office.json` with your monitor URL and token (or set `OFFICE_INGEST_URL` and `OFFICE_INGEST_TOKEN`), the hooks also send each action, with key-like strings masked, to your own Cloudflare dashboard; otherwise nothing is sent. Agent prompts are in Traditional Chinese.

Install in Claude Code:

```
/plugin install ai-office --marketplace York0503/ai-office-work
```

In the Claude app, add the marketplace `York0503/ai-office-work` under Customize > Plugins, then install AI Office.
"""


def hooks_json():
    def cmd(script, **extra):
        # Windows 上常常只有 python、沒有 python3（或 python3 只是微軟商店的空殼），先試 python3 再退回 python
        path = f'"${{CLAUDE_PLUGIN_ROOT}}/scripts/hooks/{script}" --plugin'
        d = {"type": "command",
             "command": f"if python3 -V >/dev/null 2>&1; then python3 {path}; else python {path}; fi"}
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
    (dest / "skills" / "ai-office-start").mkdir(parents=True)
    (dest / "skills" / "ai-office-start" / "SKILL.md").write_text(MONITOR_SKILL, encoding="utf-8")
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

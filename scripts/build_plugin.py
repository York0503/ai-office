#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""產生 Claude 外掛資料夾 plugins/ai-office/（Claude App、Cowork、Claude Code 都能裝）。

  python3 scripts/build_plugin.py          重新產生
  python3 scripts/build_plugin.py --check  只檢查有沒有跟來源對齊，沒對齊以 1 結束（CI 用）

外掛裡的檔案全部從專案本身複製過來，不要直接改 plugins/ai-office/ 裡的東西：
  .claude/agents/*.md                 → agents/
  .claude/hooks/{office_hook,office_notice,office_config,office_open}.py → scripts/hooks/
  CLAUDE.md                           → skills/boss/references/office-rules.md
  config/office.example.json、LICENSE → 同樣路徑（office_config.py 會讀設定範本）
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
VERSION = "0.7.1"
HOOK_SCRIPTS = ("office_hook.py", "office_notice.py", "office_config.py", "office_open.py")

MANIFEST = {
    "name": NAME,
    "displayName": "AI Office",
    "version": VERSION,
    "description": "AI 辦公室：專案經理、7 個部門主管、5 個組長、31 個員工的 subagents；可把事件端對端加密後送到你自己的 Cloudflare 監控後台。",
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

主管和組長往下派人時也一樣加 `ai-office:` 前綴。
"""

MONITOR_SKILL = """---
name: start
description: 打開 AI 辦公室的監控畫面，讓使用者在另一個視窗即時看到這個對話和其他對話裡所有 agent 在做什麼（包含第三方外掛和內建的 agent）。使用者說「打開監控」「叫出監控畫面」「我要看 agent」或輸入 /ai-office:start、/start 時使用。第一次用、還沒設定時，帶使用者完成設定。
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
- **`NO_KEY`**：有監控網址，但沒設端對端加密的公鑰（或把私鑰放在公鑰的位置），監控資料不會送出。告訴使用者：監控資料會在本機用公鑰加密，只有持有私鑰的監控畫面解得開，存在 Cloudflare 的只有密文。請使用者**自己在終端機**執行 `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/hooks/office_open.py" --gen-keys`（腳本的 `NO_KEY` 說明裡已經印好含實際路徑、可以直接貼上的指令，把那行給使用者；使用者的終端機沒有 `${CLAUDE_PLUGIN_ROOT}` 這個變數），它會產生一對鑰匙並印出公鑰（`AIO-PK1-` 開頭）、私鑰（`AIO-SK1-` 開頭）和指紋，不寫任何檔案。**公鑰**交給雲端環境或設定：用環境變數 `OFFICE_SETUP_E2E` 傳給 `office_open.py --setup --url 網址`（只收公鑰）、或自己加進 `~/.claude/ai-office.json` 的 `monitor.e2e_pubkey`、或設環境變數 `OFFICE_E2E_PUBKEY`。**私鑰**存進有端對端加密的密碼管理器，要看監控時貼到監控畫面，並確認畫面上的指紋和產生時一樣；貼上後會留在那個瀏覽器（不勾「記住這台裝置」留到分頁關閉），所以 agent 在這台電腦跑時，請使用者改用手機或另一台裝置看。你（Claude）不要代跑 `--gen-keys`（私鑰會出現在對話紀錄裡），不要把私鑰印出來、放進指令參數或寫進任何檔案；使用者若把私鑰貼到對話裡，提醒他重新產生一對。
- **`NO_CRYPTO`**：找不到 Python 的 `cryptography` 套件（加密只用它，沒有就完全不送）。請使用者在自己的終端機執行 `python3 -m pip install --user cryptography`，裝好後再試一次。
- **`UNREACHABLE`** 或 **`REJECTED`**：照腳本印出的原因告訴使用者。`REJECTED` 通常是 INGEST_TOKEN 不對；`UNREACHABLE` 可能是沒網路，或是在雲端環境裡、網路設定沒放行監控網址。

限制要老實說：一般 Chat 分頁沒有 hooks，看不到；Code 分頁、Claude Code 和 Cowork 才看得到。外掛剛裝好時，hooks 要在**新開的對話**才會載入；設定檔每次都會重新讀，寫好之後馬上生效。
"""

README = """# AI Office 外掛

這個資料夾是由 `scripts/build_plugin.py` 產生的，請不要直接修改；改專案裡的來源檔案後重新執行那支腳本。

AI 辦公室是一間由 Claude subagents 組成的軟體公司：專案經理、7 個部門主管、5 個組長和 31 個員工，每個角色都有自己的性格和職責。安裝後用 `/ai-office:boss` 讓 Claude 當老闆，判斷規模、分派部門、最後交付成果。

如果在自己電腦建立 `~/.claude/ai-office.json` 填上監控網址、密碼和端對端加密的公鑰（或設定環境變數 `OFFICE_INGEST_URL`、`OFFICE_INGEST_TOKEN`、`OFFICE_E2E_PUBKEY`），hooks 會把每個動作送到你自己的 Cloudflare 監控後台。送出前會遮罩看起來像金鑰的字串，再在本機用公鑰加密（每筆事件一對臨時 X25519 鑰匙 → HKDF-SHA256 → AES-256-GCM），只有持有私鑰的監控畫面解得開，存在 Cloudflare 的只有密文；沒設網址或公鑰就不會送出任何資料。範本檔（外掛的 `config/office.example.json`）裡的 `monitor.ingest_url`、`monitor.e2e_pubkey` 不會被讀取，這兩個值只認環境變數、個人設定檔（`~/.claude/ai-office.json` 或 `OFFICE_CONFIG`）和專案裡不上傳的 `config/office.json`。

`~/.claude/ai-office.json` 的內容：

```json
{"monitor": {"ingest_url": "https://ai-office.你的子網域.workers.dev/ingest", "ingest_token": "<你的 INGEST_TOKEN>", "e2e_pubkey": "AIO-PK1-<你的公鑰>"}}
```

兩把鑰匙請**自己在終端機**執行 `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/hooks/office_open.py" --gen-keys` 產生（`${CLAUDE_PLUGIN_ROOT}` 換成這個外掛資料夾的實際路徑；不要叫 Claude 代跑，私鑰會留在對話紀錄裡）。它一次產生一對並自我測試，印出公鑰、私鑰和指紋，不寫任何檔案：

- **公鑰**（`AIO-PK1-` + 43 字元）：放進上面的 `monitor.e2e_pubkey` 或環境變數 `OFFICE_E2E_PUBKEY`。
- **私鑰**（`AIO-SK1-` + 86 字元）：存進有端對端加密的密碼管理器，要看監控時貼到監控畫面。貼上後會留在那個瀏覽器（不勾「記住這台裝置」也會暫存在瀏覽器的資料夾直到分頁關閉，勾了一直存著），頁面每次載入都會自動讀取。絕不放進雲端環境、GitHub、Cloudflare、設定檔或任何檔案（包括 `.claude/settings*.json`）。私鑰放在公鑰的位置會被當成沒設。
- **指紋**（8 位小寫十六進位）：產生時和監控畫面都會顯示，一樣才代表是同一對。

監控畫面需要 Chrome 133、Firefox 130、Safari 17 或更新的瀏覽器。

加密需要 Python 的 `cryptography` 套件（`python3 -m pip install --user cryptography`）；沒有就完全不送。

要知道的限制（詳見專案 README 的「端對端加密的限制」和「Cloudflare 免費方案的上限」）：

- **在跑 agent 以外的裝置看**：agent 在你自己電腦跑時，不要用同一台電腦、同一個作業系統使用者的瀏覽器看監控，私鑰會寫進瀏覽器的資料夾，agent 讀得到。請用手機或另一台裝置，最好是沒裝擴充套件的瀏覽器設定檔。
- **監控畫面可以被換掉**：頁面每次載入都會讀已存的私鑰，不用等你重貼。能換掉頁面的有能推部署分支的人（包括 agent）、Cloudflare 本身、拿得到 `CLOUDFLARE_API_TOKEN` 的人（包括有 admin 權限、能新增 workflow 的 agent）。你能做的：不勾「記住這台裝置」、打開 GitHub Actions 通知留意不明的部署。
- **監控不是完整紀錄**：環境裡只有公鑰，agent 讀不到內容；但持有公鑰和 INGEST_TOKEN 的人（包括 agent）可以偽造事件（例如假裝已結束）、灌爆每日上限；Cloudflare 可以刪除、重排、重複事件，畫面看不出來。
- **metadata**：Cloudflare 看得到時間、連線 IP、對話代號（同一對話的事件可以被關聯在一起）；密文長度精確反映明文長度，可以推出事件種類和數量。
- **免費方案的上限**：Cloudflare 免費方案的 Workers 和 Durable Objects 每天各 10 萬次請求、Durable Objects 每天 10 萬列寫入（刪除也算）、整個帳號 5 GB 儲存，00:00 UTC 重置；監控畫面的輪詢也算請求。超過每日上限回 429、Cloudflare 額度或儲存用完回 503，都只影響監控紀錄，agent 照常工作，送不出去的事件不會重送。監控畫面上方顯示今天用量。預設永久保留，遲早會寫滿，請在 `office/wrangler.toml` 設 `RETENTION_DAYS`。
- **安全鎖是防呆，不是安全邊界。**

設定好之後，在另一個瀏覽器視窗打開監控畫面的「總覽」，就能一次看到所有對話裡哪些 agent 在做什麼，不用一個一個點開。

Agents 和 hooks 在 Cowork 和 Claude Code 裡會載入；一般聊天只會用到 skill。

## English

AI Office is a software company made of Claude subagents: a project manager, 7 department heads, 5 team leads and 31 staff, each with its own role and personality. Run `/ai-office:boss` and Claude acts as the boss: it sizes up your request, dispatches the right departments and delivers the result. If you create `~/.claude/ai-office.json` with your monitor URL, token and end-to-end public key (or set `OFFICE_INGEST_URL`, `OFFICE_INGEST_TOKEN` and `OFFICE_E2E_PUBKEY`), the hooks send each action to your own Cloudflare dashboard, with key-like strings masked and the whole event encrypted locally to your public key (ephemeral X25519 + HKDF-SHA256 + AES-256-GCM) so only the dashboard holding your private key can read it; without a URL and public key nothing is sent. Generate the key pair yourself in a terminal with `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/hooks/office_open.py" --gen-keys`, with `${CLAUDE_PLUGIN_ROOT}` replaced by this plugin folder's path (don't ask Claude to run it: the private key would end up in the transcript). It prints a public key (`AIO-PK1-...`), a private key (`AIO-SK1-...`) and a fingerprint, and writes no files. The public key goes in your config or cloud environment (the hooks ignore `monitor.ingest_url` and `monitor.e2e_pubkey` in the bundled template; only environment variables, your personal config file and an uncommitted `config/office.json` count). Keep the private key in a password manager with end-to-end encryption and paste it into the dashboard, never into any file or cloud environment; check that the fingerprint matches. Once pasted, the browser keeps it (until the tab closes, or for good if you tick "remember"), and every page load reads it again. Encryption needs the Python `cryptography` package; the dashboard needs Chrome 133+, Firefox 130+ or Safari 17+. Limits: agents only see the public key and can't decrypt events. Watch the dashboard on a device other than the one running agents (not the same computer and OS user's browser), ideally your phone or a browser profile with no extensions. Whoever can change the dashboard page — anyone who can push to your Worker's deploy branch (agents included), Cloudflare itself, or anyone who can use `CLOUDFLARE_API_TOKEN` (including an agent with admin rights that adds a workflow) — can serve a page that reads the stored private key on the next load, without you pasting it again; leave "remember" unticked and turn on GitHub Actions notifications to spot unknown deploys. The monitor is not a complete record: anyone holding the public key and INGEST_TOKEN (agents included) can forge events or use up the daily cap, and Cloudflare can drop, reorder or duplicate events unnoticed. Cloudflare sees timing, IPs and session ids, and ciphertext length exactly tracks plaintext length. On Cloudflare's free plan, Workers and Durable Objects each allow 100,000 requests a day (dashboard polling counts), Durable Objects allow 100,000 rows written a day (deletes count) and 5 GB of storage per account, reset at 00:00 UTC; over our daily cap the Worker returns 429, out of Cloudflare quota or storage it returns 503; either way new events are dropped and not resent, and agents keep working. Events are kept forever unless you set `RETENTION_DAYS` in `office/wrangler.toml`. The guards are safety nets, not a security boundary. Agent prompts are in Traditional Chinese.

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
    # office_hook 是 async，輸出使用者看不到；沒設加密公鑰（或私鑰貼錯地方）的提示靠這支同步、很快結束的 hook 顯示
    h["SessionStart"] = [{"hooks": [cmd("office_notice.py", timeout=10)]}, office]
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
    (dest / "skills" / "start").mkdir(parents=True)
    (dest / "skills" / "start" / "SKILL.md").write_text(MONITOR_SKILL, encoding="utf-8")
    (dest / "skills" / "boss" / "references").mkdir(parents=True)
    (dest / "skills" / "boss" / "SKILL.md").write_text(SKILL, encoding="utf-8")
    shutil.copy2(ROOT / "CLAUDE.md", dest / "skills" / "boss" / "references" / "office-rules.md")
    (dest / "hooks").mkdir()
    (dest / "hooks" / "hooks.json").write_text(dump(hooks_json()), encoding="utf-8")
    (dest / "scripts" / "hooks").mkdir(parents=True)
    for name in HOOK_SCRIPTS:
        shutil.copy2(ROOT / ".claude" / "hooks" / name, dest / "scripts" / "hooks" / name)
    # office_config.py 從自己往上兩層找設定範本（組織表 roster.json 只有監控畫面用，hooks 不再讀，所以不放進外掛）
    for rel in ("config/office.example.json",):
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

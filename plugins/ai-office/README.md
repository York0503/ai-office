# AI Office 外掛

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

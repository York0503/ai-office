# AI Office 外掛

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

# 設定 / Configuration

所有私人和可調整的設定都在這個資料夾。**只有 `office.example.json` 和這份說明會上傳**，其他檔案都被 `.gitignore` 擋住。

All private and adjustable settings live here. **Only `office.example.json` and this README are committed**; everything else in this folder is gitignored.

## 怎麼用 / How to use

```bash
cp config/office.example.json config/office.json   # 填你的真實設定 / fill in your real values
```

程式讀設定的順序：**環境變數 → `~/.claude/ai-office.json`（個人設定，外掛也讀得到，可用 `OFFICE_CONFIG` 指定別的位置）→ `config/office.json` → `config/office.example.json`**。
雲端對話是從 GitHub 複製專案，看不到 `office.json`，所以雲端要用的值請放在 claude.ai/code 雲端環境的設定裡。

Lookup order: **environment variables → `~/.claude/ai-office.json` (personal, also read by the plugin; override with `OFFICE_CONFIG`) → `config/office.json` → `config/office.example.json`**. Cloud sessions clone from GitHub and can't see `office.json`, so put cloud values in your cloud environment settings.

## 每個設定放哪裡 / Where each setting goes

| 設定 Setting | `office.json` | 雲端 Cloud | GitHub Secrets | 用途 Purpose |
|---|---|---|---|---|
| `monitor.ingest_url` | ✓ | 環境變數 `OFFICE_INGEST_URL` | | 監控後台網址（結尾 `/ingest`）/ monitor ingest URL |
| `monitor.ingest_token` | ✓ | Network secret（Authorization: Bearer …） | `OFFICE_INGEST_TOKEN` | hooks 送事件用的密碼 / token for sending events |
| `monitor.view_token` | ✓ | | `OFFICE_VIEW_TOKEN` | 看監控畫面的密碼 / password for the dashboard |
| `monitor.e2e_pubkey` | ✓（範本不放這欄，自己加）| 環境變數 `OFFICE_E2E_PUBKEY` | 不要放 / never | 端對端加密的**公鑰**（`AIO-PK1-` + 43 字元），用 `python3 .claude/hooks/office_open.py --gen-keys` 自己在終端機產生。沒有就不送監控資料；只放公鑰，私鑰（`AIO-SK1-` 開頭）放這裡會被當成沒設。私鑰存在有端對端加密的密碼管理器，要看監控時貼到監控畫面（貼上後會留在那個瀏覽器裡），不放進任何檔案或雲端環境，也不要在跑 agent 的同一台電腦上看。公鑰解不開資料，但拿到它的人可以偽造事件，所以不要放進公開專案，雲端請用個人環境 / end-to-end **public key** (`AIO-PK1-` + 43 chars), generated in your own terminal with `python3 .claude/hooks/office_open.py --gen-keys`; nothing is sent without it. Public key only: a private key (`AIO-SK1-`) here is treated as unset. Keep the private key in an end-to-end encrypted password manager and paste it into the dashboard when you want to look (the browser keeps it after that); never put it in any file or cloud environment, and don't view the dashboard on the machine that runs the agents. The public key can't decrypt, but anyone holding it can forge events, so keep it out of public repos and use a personal cloud environment |
| `monitor.send_thinking` | ✓ | 環境變數 `OFFICE_SEND_THINKING` | | 要不要送思考摘要（實驗）/ send thinking summaries (experimental) |
| `cloudflare.account_id` | ✓ | | `CLOUDFLARE_ACCOUNT_ID` | 在自己電腦部署用 / for local deploys |
| `cloudflare.api_token` | ✓ | | `CLOUDFLARE_API_TOKEN` | 在自己電腦部署用 / for local deploys |
| `guard.tool_repo` | ✓ | 環境變數 `OFFICE_TOOL_REPO` | | 公開工具專案的名稱 / name of the public tool repo |
| `guard.tool_paths` | 範本 template | | | 公開專案允許的檔案 / files allowed in the public repo |
| `sync.upstream_repo` | 範本 template | Repository variable `OFFICE_UPSTREAM_REPO` | | 私人專案要從哪裡同步工具 / where the private repo syncs the tool from |

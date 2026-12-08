---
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

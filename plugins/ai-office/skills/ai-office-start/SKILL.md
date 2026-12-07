---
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

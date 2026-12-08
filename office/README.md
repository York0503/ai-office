# 監控後台 / Monitor backend

Cloudflare Worker + Durable Object（SQLite）。推到 main 時由 `.github/workflows/deploy-office.yml` 自動部署。

| 路徑 Path | 用途 Purpose |
|---|---|
| `POST /ingest` | hooks 送事件進來，需要 `Authorization: Bearer <INGEST_TOKEN>`；body `{"events":[{"ts","sid","blob"}]}`，最多 100 筆，任一筆不合格整包 400（`{"error":"invalid event","index":i}`）；`ts` 跟伺服器時間差超過 10 分鐘整包 400（`{"error":"ts out of range","index":i}`）；超過每日上限整包 429（`{"error":"daily limit"}`）；Cloudflare 的額度或儲存用完、寫入失敗時回 503。單筆 blob 最多 32800 字元 |
| `GET /` | 監控畫面；第一次用 `/?k=<VIEW_TOKEN>` 打開，之後記在 cookie |
| `GET /?demo=1` | 示範模式（登入後） |
| `GET /api/sessions?since=&limit=` | 對話列表 `{sessions:[{sid,first_ts,last_ts,n}], retention_days}`，依最後活動由新到舊；`retention_days` 是目前生效的保留天數（0 = 永久）；另有 `usage` 欄位回報今天的用量（欄位內容見 `src/index.js` 檔頭註解），監控畫面上方用它顯示用量 |
| `GET /api/overview?hours=&per=&after=` | 總覽 `{now,retention_days,truncated,sessions:[{sid,first_ts,last_ts,n,reset,skipped,events:[{id,ts,blob}]}]}`。`after=<sid>:<id>,...`（最多 24 組）只回該對話 id 之後的新事件；新事件超過 `per` 筆、或沒給 after 時 `reset=true`（畫面整個換掉）。所有 blob 合計最多 4,000,000 字元，放不下時只留最新幾筆（`reset=true`），之後的對話 `skipped=true`、`events=[]`，有截斷時 `truncated=true`。同樣附 `usage` 欄位 |
| `GET /api/events?sid=&after_id=&from=&to=&limit=` | 某個對話的事件 `{events:[{id,ts,blob}],next_after_id,more}`，可分頁 |

兩個密碼用 Worker secret 設定：`INGEST_TOKEN`、`VIEW_TOKEN`。

**資料都是端對端加密的密文**：hooks 在本機用使用者的公鑰加密後才送出（每筆事件一對臨時 X25519 鑰匙 → HKDF-SHA256 → AES-256-GCM），Worker 只存時間（`ts`）、對話代號（`sid`）和密文（`blob`），看不到內容；只有在瀏覽器貼上私鑰的監控畫面解得開。但監控畫面本身也是這個 Worker 提供的：能換掉 Worker 的人（能推 main 的人或 agent、Cloudflare 本身、拿得到 `CLOUDFLARE_API_TOKEN` 的人）可以換一個頁面，讀走瀏覽器裡已存的私鑰（頁面每次載入都會讀，不用等使用者重貼）。完整的限制見專案 README 的「端對端加密的限制」。Worker 只收版本 byte 為 `0x02`、解碼後至少 61 bytes 的 blob，其他（包括 `0x01`）一律 400。監控畫面需要支援 WebCrypto X25519 的瀏覽器（Chrome 133、Firefox 130、Safari 17 以上）。舊版明文 hook 送來的事件會被拒絕（400），舊版的明文資料表在新版第一次啟動時刪除。

**資料保留**：由 `RETENTION_DAYS` 控制（`wrangler.toml` 的 `[vars]`）。預設不設 = 永久保留；只接受正整數字串（例如 `"30"`），`"30d"`、小數、負數、0、空字串、非數字都視為永久。設了之後，比這更舊的事件會在寫入新事件時被清掉（同一個實例每 10 分鐘最多一次）。改完要重新部署才生效：合併到 main 會由 `deploy-office.yml` 自動部署，或到 Actions 手動 Run workflow。

**每日上限**：`DAILY_MAX_EVENTS`（筆數）、`DAILY_MAX_BYTES`（blob 字元數），預設值見 `wrangler.toml`，已調到 Cloudflare 免費方案撐得住的範圍；以伺服器 UTC 日計，超過整包 429、一筆都不存；格式不對時用 `src/limits.js` 裡的預設值。

這些變數**只能在 `wrangler.toml` 設**：在 Cloudflare 後台設的值每次部署會被清掉。

**Cloudflare 免費方案**（來源：GitHub `cloudflare/cloudflare-docs` production 分支的 `src/content/partials/durable-objects/durable-objects-pricing.mdx`、`src/content/docs/durable-objects/platform/pricing.mdx`、`src/content/docs/workers/platform/limits.mdx`）：Workers 和 Durable Objects 請求各每天 100,000 次；SQLite 寫入列數每天 100,000 列（刪除也算）、讀取列數每天 5,000,000 列；SQL 儲存整個帳號 5 GB。超過時該類操作直接報錯（Workers 請求超過會回 Error 1027，連監控畫面都打不開），00:00 UTC 重置。每筆事件會寫入多列（`events_v2` 和它的索引、`sessions_v2` 和它的索引、`daily_usage`；實測數字見 `wrangler.toml` 註解），所以每日事件上限遠小於 10 萬；監控畫面每次輪詢也各算一次請求。預設永久保留，遲早會寫滿 5 GB，之後寫入一律失敗（503），請及早設 `RETENTION_DAYS`。429 和 503 都只影響監控紀錄，agent 照常工作；hook 不會重送失敗的事件。

本機測試：`node office/test/worker_test.mjs`（自動啟停 `wrangler dev --local` 並跑完整測試）；`node office/test/worker_test.mjs --serve` 只啟動本機 Worker 給其他測試用。

部署後的網址格式：`https://ai-office.<你的子網域>.workers.dev`（第一次部署前要先在 Cloudflare 打開一次 Workers & Pages，才會建立 workers.dev 子網域）。

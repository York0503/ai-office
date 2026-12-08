# 修改紀錄 / Changelog

每一筆修正都照這個格式寫，之後出錯時可以從這裡回查最近改過哪裡：

- **問題**：看到什麼不對
- **怎麼發現**：誰、在哪裡、怎麼看到的
- **原因**：為什麼會這樣
- **修法**：改成什麼
- **改了哪些檔案**
- **怎麼確認修好**：用什麼方法驗證，結果如何
- **還要注意**：沒解決或可能受影響的地方

---

## v0.7.1（2026-12-08）公開專案不再部署監控後台

### 1. 公開的工具專案也會部署、還會覆寫密碼
- **問題**：v0.7.0 同步到公開專案、合併後，公開專案的「部署監控後台」也跑了，部署到同一個 Worker，並用公開專案自己的 secret 覆寫 INGEST_TOKEN、VIEW_TOKEN。
- **怎麼發現**：合併公開專案的同步 PR 後檢查 Actions 紀錄。當時兩邊密碼相同，沒有壞掉；但之後只在私人專案換密碼，公開專案下次合併就會把舊密碼蓋回去。
- **原因**：部署流程只看有沒有設 `CLOUDFLARE_API_TOKEN`，不分公開或私人專案。
- **修法**：公開專案預設略過部署，Actions 摘要會寫出原因並建議刪掉沒用到的 Cloudflare secret；真的要從公開專案部署，設 repository variable `OFFICE_DEPLOY_PUBLIC` = `true`。README 的第一次設定改成把 secret 設在私人專案。
- **改了哪些檔案**：`.github/workflows/deploy-office.yml`、`README.md`、`CHANGELOG.md`、`scripts/build_plugin.py`、`plugins/ai-office/`（重新產生）
- **怎麼確認修好**：合併後看私人專案的部署照常成功，公開專案同步合併後部署那一步顯示略過。
- **還要注意**：公開專案裡的 Cloudflare secret 要到 GitHub 設定頁手動刪掉（雲端對話裡的 agent 沒有權限動 secret）。

---

## v0.7.0（2026-12-07）監控資料端對端加密（兩把鑰匙）、拿掉派工限制

### 1. 上傳到 Cloudflare 的監控資料是明文
- **問題**：hooks 把完整事件（使用者的話、指令、檔案路徑、cwd、思考摘要）明文送到 Cloudflare，Worker 和 Cloudflare 都看得到。
- **怎麼發現**：使用者要求第三方只能看到密文。
- **原因**：原本的設計只做金鑰遮罩，沒有加密。
- **修法**：hooks 在本機加密每一筆事件，只送 `{ts, sid, blob}`；加密方式在第 2 輪改成公鑰／私鑰兩把鑰匙（見第 4 項）。沒有公鑰或沒有 Python `cryptography` 套件時完全不送（第 1 輪修正後已拿掉 openssl 備援，見第 3 項）。Worker 改存密文（`events_v2`、`sessions_v2`），一筆不合格整包拒收，舊明文表在第一次啟動時刪除；保留天數改成 `RETENTION_DAYS`（預設永久）；監控畫面加 CSP。新增同步的 `office_notice.py`，有監控網址卻沒公鑰時在對話開始提示一次。`office_open.py` 和 curl 帶 `User-Agent: ai-office-hook/1.0`（Cloudflare 會擋 urllib 預設 UA，error 1010），連線檢查前先在本機確認公鑰和加密工具（新代碼 `NO_KEY`、`NO_CRYPTO`）。
- **改了哪些檔案**：`.claude/hooks/office_config.py`、`office_hook.py`、`office_open.py`、`office_notice.py`（新）、`.claude/settings.json`、`office/src/index.js`、`office/src/dashboard.html`（瀏覽器端解密、貼上私鑰）、`office/wrangler.toml`、`office/README.md`、`office/test/worker_test.mjs`（新）、`office/test/interop_test.mjs`（新）、`office/test/interop_gen.py`（新）、`office/test/dashboard_test.mjs`（新）、`office/test/dashboard_stub_server.mjs`（新）、`scripts/build_plugin.py`、`scripts/test_office.py`、`README.md`、`config/README.md`、`config/office.example.json`、`plugins/ai-office/`（重新產生）
- **怎麼確認修好**：`python3 scripts/test_office.py` 攔下實際送出的 body，確認找不到 prompt、指令、路徑、cwd、session_id 的任何 6 字以上片段；`node office/test/interop_test.mjs` 確認 Python 加密、瀏覽器 WebCrypto 解得開；`node office/test/worker_test.mjs` 用 `wrangler dev --local` 確認明文整包 400、API 只回 `{id, ts, blob}`、保留和 CSP 正確。
- **還要注意**：Worker 部署後舊的明文監控資料會被刪除且無法還原；舊版 hooks 送來的明文會被拒收，所有電腦要一起更新。私鑰掉了舊資料就解不開。監控畫面要貼上私鑰才能看。

### 2. 拿掉派工守門
- **問題**：派工階層檢查和每輪上限擋住了正常工作。
- **怎麼發現**：使用者要求解除派工限制，保留安全鎖。
- **原因**：`dispatch_guard.py` 在 `UserPromptSubmit` 和 `PreToolUse(Agent|Task)` 擋人。
- **修法**：刪掉 `dispatch_guard.py`（專案和外掛）和它的掛載；範本拿掉 `limits.max_dispatch_per_round`、`guard.enforce_hierarchy`；`OFFICE_MAX_DISPATCH` 不再有作用。`guard_push.py`、commit 前金鑰檢查、敏感檔擋推不變。
- **改了哪些檔案**：`.claude/hooks/dispatch_guard.py`（刪除）、`.claude/settings.json`、`config/office.example.json`、`config/README.md`、`scripts/build_plugin.py`、`scripts/test_office.py`、`README.md`、`.claude-plugin/marketplace.json`、`.github/workflows/plugin-check.yml`、`plugins/ai-office/`（重新產生）
- **怎麼確認修好**：流程測試確認專案和外掛的 hooks 都沒有會擋 Agent / Task 的同步掛載，實際連派 50 次都沒被擋；守門和金鑰檢查的測試照常通過。
- **還要注意**：派工規矩現在只靠 `CLAUDE.md` 和各角色說明，沒有機制強制。

### 3. 第 1 輪修正（品保部、平台部審查後）
- **問題**：審查找到 14 項：openssl 備援會把 AES 子金鑰放進程序參數；commit 前掃描抓不到 e2e 金鑰；`OFFICE_DEBUG` 的 log 會寫出明文；單獨的 surrogate 讓整筆事件被丟；Worker 可以被灌爆（任意 ts、65536 字元 blob、沒有每日上限）；總覽每次都抓全部事件；dashboard 可被 `__proto__` 類 agent_id 汙染；`RETENTION_DAYS` 寫錯時行為不明；設定檔先寫後 chmod；金鑰 padding 規則兩邊不一致；dispatch_guard 的殘留程式；文件沒寫清楚剩下的風險。
- **怎麼發現**：品保部和平台部審查 v0.7.0。
- **原因**：第一版以「能加密、能解密」為主，沒有逐一考慮除錯、異常輸入、濫用和文件誠實度。
- **修法**：
  1. 拿掉 openssl 備援（使用者決定），只用 `cryptography`；沒有就完全不送。`office_notice.py`、`office_open.py`（`NO_CRYPTO`）提示 `python3 -m pip install --user cryptography`。
  2. 金鑰掃描加上端對端加密鑰匙的規則（第 4 項改成抓 `AIO-SK1-` 私鑰格式，並標出 `AIO-PK1-` 公鑰）；`ai-office.json` 列為敏感檔；`.gitignore` 加 `.claude/settings.local.json`。
  3. `office_hook.py` 的除錯 log 只記事件類型和例外類別名稱，不再寫例外 repr（裡面可能有 prompt）。
  4. 單獨 surrogate 用 `errors="replace"` 編碼，整筆照送。
  5. Worker：`ts` 跟伺服器時間差超過 10 分鐘整包 400；blob 上限 65536 → 32800 字元（= 24600 bytes；第 4 項改格式後 hook 端明文上限是 24539 bytes，Python `E2E_MAX_BLOB` 和 Worker `MAX_BLOB_CHARS` 同值並互相註明）；每日上限 `DAILY_MAX_EVENTS`（20 萬筆）、`DAILY_MAX_BYTES`（2 億字元），超過 429；常數和解析函式移到 `office/src/limits.js`。
  6. 總覽增量抓取：`/api/overview` 加 `after=<sid>:<id>,...`，只回新事件，回 `reset`、`skipped`、`truncated`、`retention_days`；回應的 blob 合計最多 400 萬字元。`/api/sessions` 改回 `{sessions, retention_days}`。
  7. `RETENTION_DAYS`（和 `DAILY_*`）只接受正整數字串，其他一律永久（`DAILY_*` 用預設）；`wrangler.toml` 註明只能在那裡設，Cloudflare 後台設的值每次部署會被清掉。
  8. `office_open.py` 用 `os.open(..., 0o600)` 直接建立設定檔，已存在的檔案也改成 0600；`KEY_HELP` 改為「不要放進 GitHub、Cloudflare 或任何專案檔案」。
  9. 鑰匙格式規則 Python 和 dashboard 兩邊一致（第 4 項改成 `AIO-PK1-` / `AIO-SK1-` 格式），`interop_test.mjs` 加共用測試向量，同時比對 Python 和 dashboard。
  10. 監控畫面（前端組）：用 `Object.create(null)` / `Map` 防 `__proto__` 類 agent_id；總覽改增量抓取，筆數顯示「≥N」；SubagentStop 的 agent 類型從同一個 agent_id 補上，判斷不了時顯示「未知 agent」；顯示保留天數；`parseKey` 照共用規則；移除 `DispatchBlocked`。登入頁和監控畫面加 `translate="no"` 與 `<meta name="google" content="notranslate">`。
  11. 清掉 dispatch_guard 移除後沒人用的 `office_config.load_roster`；外掛不再附 `office/src/roster.json`（hooks 不讀了），更新 `build_plugin.py` 過時的註解。
  12. 文件誠實寫出剩下的風險（README「端對端加密的限制」，第 4 項改成兩把鑰匙後整段重寫）：能改 Worker 或 main 的人（含 agent）可以換掉頁面偷鑰匙；安全鎖是防呆不是防賊；Cloudflare 看得到時間、長度、筆數、IP；舊明文刪除後約 30 天內可用時間點還原救回；雲端請用個人環境、鑰匙不可放 `.claude/settings*.json`。README 更正「只用 Python 標準庫」：hooks 需要 `cryptography`，interop / dashboard 測試需要 Node 和 playwright。
- **改了哪些檔案**：`.claude/hooks/office_config.py`、`office_hook.py`、`office_open.py`、`.gitignore`、`office/src/index.js`、`office/src/limits.js`（新）、`office/src/dashboard.html`、`office/wrangler.toml`、`office/test/worker_test.mjs`、`office/test/interop_test.mjs`、`office/test/interop_gen.py`、`office/test/dashboard_test.mjs`、`office/test/dashboard_stub_server.mjs`、`scripts/build_plugin.py`、`scripts/test_office.py`、`README.md`、`office/README.md`、`config/README.md`、`CHANGELOG.md`、`plugins/ai-office/`（重新產生）
- **怎麼確認修好**：`python3 scripts/test_office.py`（新增：沒有 cryptography 時一個 byte 都不送且提示安裝指令、程式碼裡沒有 openssl 後端、hex/base64/JSON/env 形式的 e2e 金鑰都被 `find_secrets` 和 `check_secrets.py` 抓到而雜湊不誤判、`OFFICE_DEBUG=1` 加單獨 surrogate 時 log 裡找不到 prompt、surrogate 事件照送、設定檔 0600、Python 和 Worker 的 blob 上限同值、最大的 hook 事件不會再被截斷）；`node office/test/worker_test.mjs`（ts 範圍、blob 邊界 32800、每日上限 429、`RETENTION_DAYS` 各種寫法、總覽 after / reset / skipped / truncated、400 萬字元上限、登入頁 notranslate）；`node office/test/interop_test.mjs`（共用金鑰向量）。
- **還要注意**：hooks 現在一定要有 `cryptography`，沒裝的電腦監控會整個停掉（只會在對話開始提示一次）。電腦時間差超過 10 分鐘時事件會被拒收，hook 不會重送。`/api/sessions` 回傳格式變了，舊版監控畫面要一起更新（同一個 Worker 提供，部署時就會一起換）。

### 4. 第 2 輪修正：改用兩把鑰匙（公鑰加密、私鑰解密）
- **問題**：原本是一把對稱金鑰，hooks 要用它加密，所以它一定放在跑 Claude 的環境裡，同一個環境裡的 agent 讀得到它，也就解得開所有監控資料。
- **怎麼發現**：第 1 輪修正後，README「端對端加密的限制」第一條就寫著這個風險（agent 讀得到對稱金鑰）。
- **原因**：對稱加密的加密和解密用同一把金鑰，hooks 端能加密就一定能解密。
- **修法**：改成非對稱的兩把鑰匙，舊格式完全不相容（舊的 `OFFICE_E2E_KEY` 和 `monitor.e2e_key` 已移除，因為尚未部署過，不做遷移）。
  1. **公鑰** `AIO-PK1-` + 43 字元：放雲端環境變數 `OFFICE_E2E_PUBKEY` 或 `~/.claude/ai-office.json` 的 `monitor.e2e_pubkey`，也可用 `OFFICE_SETUP_E2E` 傳給 `office_open.py --setup`（只收公鑰，收到私鑰會拒絕）。私鑰貼進公鑰設定會被當成沒設並提示。
  2. **私鑰** `AIO-SK1-` + 86 字元：存密碼管理器，只在打開監控畫面時貼到瀏覽器；不放進雲端環境、repo、設定檔或任何檔案。
  3. **指紋**：8 位小寫 hex，產生時和監控畫面都會顯示，用來確認兩邊是同一對。
  4. `office_open.py --gen-keys`：使用者自己在終端機跑，一次產生一對、自測、印出公鑰、私鑰和指紋，不寫任何檔案。
  5. 加密：每筆事件產生臨時 X25519 鑰匙對，跟公鑰做 X25519 → HKDF-SHA256 → AES-256-GCM，blob 版本 byte 為 `0x02`；Worker 只收 `0x02`。hooks 只有公鑰，加密後自己也解不開。對話代號 `sid` 改用公鑰派生的 HMAC。
  6. commit 前掃描抓私鑰格式；公鑰格式也會被標出來（不算洩漏，但不該進公開 repo）。
  7. 監控畫面用 WebCrypto 的 X25519 解密，需要 Chrome 133、Firefox 130、Safari 17 以上。
  8. README「端對端加密的限制」整段重寫：agent 讀不到內容了；持有公鑰的人（包括 agent）可以偽造事件；能推 main 的 agent 仍可換掉監控畫面，在貼私鑰時偷走（已知並接受，維持自動部署）；Cloudflare 看得到時間、長度、筆數、IP，同一對話的事件可以關聯在一起；安全鎖是防呆不是安全邊界。
- **改了哪些檔案**：`.claude/hooks/office_config.py`、`office_hook.py`、`office_open.py`、`office_notice.py`、`office/src/index.js`、`office/src/limits.js`、`office/src/dashboard.html`、`office/test/`、`scripts/test_office.py`、`scripts/build_plugin.py`、`README.md`、`config/README.md`、`office/README.md`、`CHANGELOG.md`、`plugins/ai-office/`（重新產生）
- **怎麼確認修好**：`python3 scripts/test_office.py`（新增：只持有公鑰的 hook 端拿它知道的一切（公鑰、token、sid、ts 和這些值的雜湊）當私鑰都解不開自己送出的資料；錯的私鑰、配錯的公鑰解不開；改 sid / ts（AAD）、版本 byte、臨時公鑰、nonce、密文、tag 都解不開；攔下交給 curl 的 stdin 沒有任何明文片段和鑰匙；`find_secrets` / `check_secrets.py` 抓得到私鑰和公鑰格式；只去 ASCII 空白，U+00A0 / U+3000 包住的鑰匙無效；`--gen-keys` 印出一對可互解的鑰匙且不寫任何檔案；私鑰放進 `OFFICE_SETUP_E2E` 或公鑰設定被拒絕並提示；blob 版面跟規格逐 byte 相同）；`node office/test/worker_test.mjs`（`0x01` 一律 400、`0x02` 剛好 61 bytes 合格、60 bytes 400、32800 字元上限）；`node office/test/interop_test.mjs`、`node office/test/dashboard_test.mjs`（Python 用公鑰加密、瀏覽器用私鑰解得開）。
- **還要注意**：持有公鑰的人可以偽造事件，畫面內容不能當成證據。私鑰掉了舊資料就解不開；私鑰外洩就重新產生一對、換掉公鑰。舊瀏覽器（不支援 WebCrypto X25519）打不開監控畫面。

### 5. 品保第 2 次檢查後的修正（安全邊界寫準、配合 Cloudflare 免費方案）
- **問題**：
  1. 文件把風險講得比實際小：英文摘要寫「neither Cloudflare nor the agents can read the events」、「pasted into the dashboard only when you open it」，中文寫「只在打開監控畫面時貼」、「Cloudflare 看不到內容」。實際上私鑰貼上後會留在瀏覽器，監控畫面每次載入都會自動讀取；能換掉頁面的也不只能推 main 的 agent，還有 Cloudflare 本身和拿得到 `CLOUDFLARE_API_TOKEN` 的人。
  2. 文件沒說監控不是完整紀錄（可偽造、可灌爆、Cloudflare 可刪除／重排／重複事件），也沒說密文長度會洩漏明文長度。
  3. 每日上限預設 20 萬筆 / 200 MB，遠超過 Cloudflare 免費方案撐得住的量（Durable Objects 每天 10 萬列寫入、帳號 5 GB 儲存）；超過免費額度時寫入會直接報錯，使用者也看不到今天用了多少。
  4. 監控畫面：解密快取只比對 `id` 和 `blob`，同一筆密文被換到別的對話或改了時間（`sid`、`ts` 是加密時綁定的資料）時，畫面會沿用快取的解密結果，看不出對不上；欄位型別不對的事件可能讓整頁壞掉；私鑰匯入失敗時輸入框沒清空（私鑰留在畫面上）；對話頁的「無法解密」把其他對話也算進來；「記住這台裝置」的說明讓人以為不勾就不會存。
  5. 監控網址帶 `?k=<VIEW_TOKEN>` 寫進 repo 時，commit 前檢查抓不到。
  6. hook 會讀 repo 範本檔裡的 `monitor.ingest_url`、`monitor.e2e_pubkey`：agent 改了範本，就能把監控資料導到別的網址、改用別人的公鑰加密。
- **怎麼發現**：品保部第 2 次檢查 v0.7.0；技術長到 GitHub `cloudflare/cloudflare-docs` production 分支查證免費方案的數字。
- **原因**：前幾輪的文件以「加密做得到什麼」為主，沒有逐條對照實際行為（私鑰怎麼存、誰能部署）；上限當初是照「正常重度使用」估的，沒有對照免費方案。
- **修法**（使用者決定：agent 只跑在 Anthropic 雲端、在自己電腦或手機看監控；Cloudflare 先用免費方案）：
  1. **監控畫面（前端組）**：解密快取改比對 `sid`、`ts`、`id`、`blob`；欄位型別不對的事件只標成無法顯示，不會讓整頁壞掉；私鑰匯入失敗時清空輸入框；對話頁的「無法解密」只算本對話；「記住這台裝置」說明改成：不勾也會暫存在這個瀏覽器的資料夾直到分頁關閉，勾了就一直存在這個瀏覽器。
  2. **每日上限（後端組）**：`DAILY_MAX_EVENTS`、`DAILY_MAX_BYTES` 預設調低到免費方案撐得住的範圍（`DAILY_MAX_EVENTS = 5000`、`DAILY_MAX_BYTES = 25000000`，見 `office/wrangler.toml`。實測每筆事件寫 7～9 列、保留清理保守算 3 列，5000 × 11 = 55,000 列，約為免費方案每天 10 萬列的 55%；25 MB/天約 200 天寫滿 5 GB。另外新增 `sessions_v2(last_ts)` 索引，避免對話變多後輪詢把每天的讀取額度用光）。Durable Object 寫入失敗（例如免費額度或儲存用完）回 503，不再是 500。`/api/sessions`、`/api/overview` 多一個 `usage` 欄位，監控畫面上方顯示今天的用量：用到 80% 以上變黃色；已滿、被拒收（429）或寫入失敗時變紅色，顯示「今天容量已滿，新紀錄暫停記錄，agent 可能仍在工作」。
  3. **金鑰掃描（後端組）**：`check_secrets.py`（規則在 `office_config.py`）會抓帶 `?k=`（32 位以上十六進位的 VIEW_TOKEN）的監控網址。
  4. **設定讀取（後端組）**：hook 忽略 repo 範本檔（`config/office.example.json`、外掛的 `config/office.example.json`）中的 `monitor.ingest_url`、`monitor.e2e_pubkey`，這兩個值只認環境變數、個人設定檔（`~/.claude/ai-office.json` 或 `OFFICE_CONFIG`）和不上傳的 `config/office.json`。
  5. **同步 PR 提醒（後端組）**：`sync-tool.yml` 開的同步 PR 說明加一句：`office/src` 合併到 main 會自動部署，而監控頁面讀得到瀏覽器裡的私鑰，合併前請看過。
  6. **文件（首席架構師）**：README「端對端加密的限制」整段重寫成 7 點：agent 讀不到內容；在跑 agent 以外的裝置看（自己電腦也跑 agent 時，不要用同一台、同一個作業系統使用者的瀏覽器看）；監控畫面可以被換掉，而且頁面每次載入都會讀已存的私鑰，能換頁的有能推 main 的人或 agent、Cloudflare 本身、拿得到 `CLOUDFLARE_API_TOKEN` 的人（包括有 admin 權限、能新增 workflow 的 agent），使用者能做的是不勾「記住」、打開 GitHub Actions 通知留意不明部署；監控不是完整紀錄（持公鑰和 INGEST_TOKEN 者可偽造、灌爆，Cloudflare 可刪除、重排、重複）；metadata（時間、IP、對話代號，密文長度精確反映明文長度）；私鑰用有端對端加密的密碼管理器保管、用沒裝擴充套件的瀏覽器設定檔或手機看；安全鎖是防呆。新增「Cloudflare 免費方案的上限」（額度和來源、00:00 UTC 重置、輪詢也算請求、429 / 503 / Error 1027 各會怎樣、hook 不重送、怎麼看用量、永久保留遲早寫滿、怎麼設 `RETENTION_DAYS`）和「已定案的事」。英文摘要、外掛 README、`/ai-office:start` 技能說明、`office/README.md` 同步改寫，所有「只在打開時貼」、「Cloudflare／agent 都看不到」的說法都改掉。
  7. **已定案、不做**：不做 GitHub 分支／權限保護（免費私人 repo 不支援，而且 agent 有 admin 權限）；INGEST_TOKEN 留在雲端環境，agent 讀得到（它只能送事件、不能讀資料）。評估後不做：私鑰改存 IndexedDB、事件序號、密文長度填充、改部署流程、改 hook 用 curl 帶 token 的方式。
- **改了哪些檔案**：`office/src/dashboard.html`、`office/src/index.js`、`office/src/limits.js`、`office/wrangler.toml`、`office/test/worker_test.mjs`、`office/test/dashboard_test.mjs`、`office/test/dashboard_stub_server.mjs`、`.claude/hooks/office_config.py`、`scripts/test_office.py`、`.github/workflows/sync-tool.yml`、`scripts/build_plugin.py`（外掛 README、`start` 技能說明）、`README.md`、`office/README.md`、`CHANGELOG.md`、`config/README.md`、`.claude/hooks/office_hook.py`、`.claude/hooks/office_open.py`（說明文字）、`plugins/ai-office/`（重新產生）
- **怎麼確認修好**：`python3 scripts/build_plugin.py --check` 確認外掛和來源一致；`python3 scripts/check_secrets.py` 掃過改過的文件沒有金鑰、真實網址或帶觀看密碼的網址；全文搜尋確認沒有留下「只在打開監控畫面時貼」、「neither Cloudflare nor the agents」之類的說法。`python3 scripts/test_office.py` 107 項通過；`node office/test/worker_test.mjs` 329 項通過（含用 rowsWritten 實測每筆寫入列數）；`node office/test/interop_test.mjs` 80/80；`node office/test/dashboard_test.mjs` 替身 99/99、真本機 Worker 84/84。
- **還要注意**：監控畫面被換掉、偽造事件、Cloudflare 刪改事件這幾個風險沒有解決，只是寫清楚並決定接受。免費方案的數字以 Cloudflare 官方最新文件為準，可能會變。每日上限調低後，重度使用的日子可能提早滿；滿了只是監控暫停記錄，agent 照常工作，但那段時間的事件不會補送。永久保留遲早會寫滿 5 GB，請設 `RETENTION_DAYS`。

---

## v0.6.3（2026-12-07）`/ai-office:start` 誤報連不上（HTTP 403）

### 1. 後台明明連得上，`/ai-office:start` 卻說被擋
- **問題**：在雲端環境 ai-office-work 裡，用 curl 手動送事件會回 200，但 `/ai-office:start` 回 `UNREACHABLE`（HTTP 403），還說是網路設定沒放行。
- **怎麼發現**：使用者在新的雲端對話裡比對：環境變數有設、curl 測試成功，只有檢查腳本失敗。
- **原因**：`office_open.py` 用 Python 的 urllib 檢查，送出的 User-Agent 是預設的 `Python-urllib`，Cloudflare 會直接擋這種請求、回 403。hooks 送事件用的是 curl，不受影響。403 的說明又寫死成「網路設定要放行」，把人帶錯方向。
- **修法**：檢查改成跟 hooks 一樣用 curl（密碼放暫存檔用 `-H @檔案` 傳，不出現在指令列）；沒有 curl 才用 urllib，並帶自己的 User-Agent。只有回應裡有 `X-Proxy-Error`（雲端環境的網路設定擋下）才說是網路設定，其他 403 照實顯示後台的回應。雲端沒有瀏覽器時，明講請使用者在自己的電腦或手機打開網址。另外後台忽略沒有事件名稱的資料（例如手動測試送的 `{}`），不會在畫面上多一個「unknown」對話。
- **改了哪些檔案**：`.claude/hooks/office_open.py`、`office/src/index.js`、`scripts/test_office.py`、`scripts/build_plugin.py`、`plugins/ai-office/`（重新產生）
- **怎麼確認修好**：測試裡加一個模擬 Cloudflare 的伺服器，遇到 `Python-urllib` 就回 403。舊版腳本對它跑，輸出跟使用者看到的一字不差；新版有 curl、沒有 curl 都回 `OK`。也測了只有雲端環境變數（沒有個人設定檔）算已設定、網路設定擋下時說明正確。74 項全部通過。
- **還要注意**：hooks 本來就是用 curl 送，只設環境變數就會送事件，這次沒有改。

---

## v0.6.2（2026-12-07）監控技能改名成 `start`

### 1. `/ai-office:ai-office-start` 名稱重複
- **問題**：選單上顯示 `/ai-office:ai-office-start`，「ai-office」出現兩次。
- **怎麼發現**：使用者要求改成 `start`。
- **原因**：外掛名稱會自動加在技能名稱前面。
- **修法**：技能改名成 `start`，選單上顯示 `/ai-office:start`。
- **改了哪些檔案**：`scripts/build_plugin.py`、`scripts/test_office.py`、`README.md`、`.claude/hooks/office_open.py`、`plugins/ai-office/`（重新產生）
- **怎麼確認修好**：流程測試全部通過，外掛資料夾裡只剩 `skills/start/` 和 `skills/boss/`。
- **還要注意**：Claude App 要更新外掛才會看到新名稱。

---

## v0.6.1（2026-12-07）監控技能改名成 `/ai-office-start`

### 1. 技能名稱要打成 `/ai-office:ai-office`，太長
- **問題**：v0.6.0 的監控技能在選單裡顯示成 `/ai-office:ai-office`。
- **怎麼發現**：使用者裝好後覺得太複雜，要求改成 `/ai-office-start`。
- **原因**：外掛的技能名稱前面一定會加上外掛名稱。
- **修法**：技能改名成 `ai-office-start`，直接輸入 `/ai-office-start` 就能用（選單上會顯示 `/ai-office:ai-office-start`）。
- **改了哪些檔案**：`scripts/build_plugin.py`、`scripts/test_office.py`、`README.md`、`.claude/hooks/office_open.py`、`plugins/ai-office/`（重新產生）
- **怎麼確認修好**：流程測試全部通過，外掛資料夾裡只剩 `skills/ai-office-start/` 和 `skills/boss/`。
- **還要注意**：Claude App 要更新外掛才會看到新名稱。

---

## v0.6.0（2026-12-07）在另一個視窗看所有 agent

### 1. 裝外掛的人，監控畫面完全收不到事件
- **問題**：在 Claude 桌面版用外掛時，監控畫面一直是空的。
- **怎麼發現**：使用者想一邊在 Claude 交代事情、一邊在另一個視窗看 agent，檢查後發現事件從來沒送到。
- **原因**：兩個原因疊在一起。(1) 外掛讀不到專案的 `config/office.json`，只能靠環境變數，沒設就什麼都不送。(2) 使用者用 Windows：hooks 一開頭就 `import fcntl`、寫 `/tmp`，Windows 沒有這兩個，hook 一啟動就失敗；外掛的指令也寫死 `python3`，Windows 常常只有 `python`。
- **修法**：設定多讀一個個人設定檔 `~/.claude/ai-office.json`（可用 `OFFICE_CONFIG` 換位置），外掛裝在哪都讀得到。檔案鎖改成跨平台（Linux／Mac 用 fcntl、Windows 用 msvcrt），暫存檔放系統暫存資料夾。外掛的 hook 指令先試 `python3`，沒有再用 `python`。事件多帶 `source`、`client`，畫面可以看出從哪個 App 來，以後接其他家的 AI 也用同一欄。
- **改了哪些檔案**：`.claude/hooks/office_config.py`、`.claude/hooks/office_hook.py`、`.claude/hooks/dispatch_guard.py`、`scripts/build_plugin.py`、`plugins/ai-office/`（重新產生）
- **怎麼確認修好**：在本機跑 `wrangler dev`，用外掛的 hook 腳本搭配個人設定檔送出三個假對話，後台收到、畫面正確顯示。流程測試新增個人設定檔、事件來源、外掛指令在 shell 裡實際跑一次（擋人的結束碼有傳回來）、hooks 不能直接 import fcntl 等項目，71 項全部通過。
- **還要注意**：沒有 Windows 電腦可以實測，msvcrt 的鎖是照文件寫的。一般 Chat 分頁沒有 hooks，看不到；雲端專案對話要在雲端環境放行監控網址、加上 Network secret 才送得出去。

### 2. 只能一個對話一個對話看
- **問題**：監控畫面一次只能選一個對話，同時開好幾個對話時還是要一個一個切。
- **怎麼發現**：使用者說每次都要點開對話才看得到 agent，很不方便，希望有一個地方直接看。
- **原因**：畫面原本是照「一個對話一輪工作」設計的。
- **修法**：新增「總覽」頁（預設打開）：最近 24 小時每個對話一張卡片，寫著你交代的事、專案資料夾、從哪個 App 來、現在狀態（工作中／等你回覆／完成／沒動靜），以及哪些 agent 在做什麼。等你回覆的排最前面。點卡片切到那個對話的辦公室畫面。後台新增 `/api/overview`，只送畫面要的欄位。第三方外掛和內建的 agent 也會出現，標成「外包」。
- **改了哪些檔案**：`office/src/index.js`、`office/src/dashboard.html`
- **怎麼確認修好**：本機 `wrangler dev` 加 Playwright 截圖，總覽顯示三個對話（一個等你回覆、一個有技術長和 Explore 在工作、一個完成），點卡片切到辦公室畫面正常，瀏覽器主控台沒有錯誤；示範模式也正常。
- **還要注意**：要等公開專案的發佈 PR 合併、自動部署之後，線上的畫面才會更新。

### 3. 新增 `/ai-office` 技能：一鍵打開監控畫面
- **問題**：每次要看監控都要自己找網址；第一次設定要手動改設定檔。
- **怎麼發現**：使用者要求一個 `/ai-office` 技能，叫出監控畫面。
- **修法**：外掛新增 `ai-office` 技能和 `office_open.py`：檢查設定、送一包空事件驗證網址和密碼（不會在畫面上多出假對話）、用瀏覽器打開監控畫面。還沒設定時帶使用者填網址和密碼，密碼用環境變數傳入、不印出來，寫進 `~/.claude/ai-office.json`。
- **改了哪些檔案**：`.claude/hooks/office_open.py`（新）、`scripts/build_plugin.py`、`scripts/test_office.py`、`README.md`
- **怎麼確認修好**：流程測試涵蓋尚未設定、設定後連線成功、連不上、缺密碼四種情況，也檢查輸出裡沒有密碼。
- **還要注意**：外掛的技能在選單裡可能顯示成 `/ai-office:ai-office`。

---

## v0.5.2（2026-12-07）發佈到公開專案被 GitHub 拒絕

### 1. 改到 workflow 檔案時，發佈推不上去
- **問題**：v0.5.1 合併後，「發佈工具到公開專案」在推送那一步失敗。
- **怎麼發現**：合併 PR 4 後看 Action 紀錄：`refusing to allow a Personal Access Token to create or update workflow .github/workflows/plugin-check.yml without workflow scope`。
- **原因**：v0.5.1 改了 `.github/workflows/plugin-check.yml`。GitHub 規定 token 要有 Workflows 權限才能推 `.github/workflows/` 的變更，說明文件只叫人開 Contents 和 Pull requests。
- **修法**：README 和 workflow 註解的 token 權限加上 Workflows；推送失敗而且是這個原因時，Action 直接說要去開 Workflows 權限。
- **改了哪些檔案**：`README.md`、`.github/workflows/publish-tool.yml`、`CHANGELOG.md`
- **怎麼確認修好**：token 加上 Workflows 權限後重跑發佈流程，推送成功，公開專案出現 PR。
- **還要注意**：token 權限要由使用者到 GitHub 設定頁改，程式改不了。

---

## v0.5.1（2026-12-07）加上流程測試

### 1. 流程沒有自動測試，改壞了不會知道
- **問題**：派工守門、監控 hook、公開專案守門、金鑰檢查、同步和發佈都沒有測試。之前的確認都是手動在暫存資料夾裡跑一次，之後有人改 hooks、agents 或組織表，壞了不會有人發現。
- **怎麼發現**：使用者要求檢查整個流程並跑一次測試。
- **原因**：專案一開始沒有測試套件。
- **修法**：新增 `scripts/test_office.py`（59 項，只用 Python 標準庫）。組織表、45 個角色、角色設定檔的工具權限和「你的部屬／你的組員」段落、CLAUDE.md 的主管表要三邊一致；每支 hook 和腳本都當黑盒子跑，專案和外掛兩份 hooks 都測：每一條合法的派工都放行、越級和跨部門擋下、外掛前綴、每輪上限和歸零、金鑰遮罩、敏感檔案不送內容、思考摘要、公開專案守門、`sync_tool.py` 兩個方向。「外掛檢查」Action 每次推送都會跑。
- **改了哪些檔案**：`scripts/test_office.py`（新）、`.github/workflows/plugin-check.yml`、`README.md`、`.claude/settings.json`
- **怎麼確認修好**：59 項全部通過，約 9 秒。故意把 `dispatch_guard.py` 的階層檢查關掉再跑一次，7 項失敗，證明測試抓得到壞掉。另外在雲端對話裡實測，老闆直接派 `ai-office:api-engineer` 會被外掛的守門 hook 擋下，訊息跟測試預期的一樣。
- **還要注意**：在 Claude App 的專案對話（project thread）裡，subagent 拿不到 Agent 工具，連 `general-purpose` 也沒有，所以主管派不出組長和員工；這是執行環境的限制，不是 agents 設定錯。官方文件寫預設可以往下三層，可能跟遠端開關有關，先在 `.claude/settings.json` 加上 `"env": {"CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH": "3"}`，明確要求往下三層（老闆 → 主管 → 組長 → 員工）。這個設定要在新開的對話才會生效，有沒有用要開新的雲端對話實測；外掛沒辦法帶這個設定，只裝外掛的專案要自己加。

---

## v0.5（2026-12-07）工作專案 main 更新後自動發佈到公開工具專案

### 1. 在工作專案補的功能，要手動搬回公開專案
- **問題**：使用者平常在私人的 `ai-office-work` 工作，缺功能就直接在那裡改、合併進 main。原本的流程只有「公開 → 私人」的「同步工具更新」，改好的工具要手動搬回公開的 `ai-office`，而且搬的時候可能把工作紀錄或金鑰一起帶出去。v0.4、v0.4.1 的外掛就還沒到公開專案。
- **怎麼發現**：使用者提出的需求。
- **原因**：工具的來源被假設成公開專案，沒有反方向的流程；`plugins/**`、`.claude-plugin/**` 也不在 `guard.tool_paths`，推到公開專案會被守門 Action 擋。
- **修法**：
  - 新增「發佈工具到公開專案」Action：只在私人專案、而且設了 repository variable `OFFICE_PUBLISH_REPO` 時跑。main 更新後用 `sync_tool.py --mirror` 只挑工具檔案，跑範圍檢查和金鑰檢查，推到公開專案的 `dev`，再開 PR 到 `main`。推送用 secret `OFFICE_PUBLISH_TOKEN`。
  - `sync_tool.py` 加 `--mirror`：不看 `sync.skip`，來源沒有的工具檔案在目的地一律刪掉；來源是 git 專案時只取 git 追蹤的檔案，被 `.gitignore` 擋住的設定和金鑰檔不會被讀到。
  - 「同步工具更新」在設了 `OFFICE_PUBLISH_REPO` 的專案略過，避免公開專案還沒合併 `dev` 時，每週把舊版拉回工作專案。
  - `guard.tool_paths` 加上 `.claude-plugin/**`、`plugins/**`。
- **改了哪些檔案**：`.github/workflows/publish-tool.yml`（新）、`.github/workflows/sync-tool.yml`、`scripts/sync_tool.py`、`config/office.example.json`、`plugins/ai-office/config/office.example.json`（產生的）、`README.md`
- **怎麼確認修好**：把工作專案和公開專案複製到暫存資料夾，在工作專案加一個 commit 進 git 的工作成果 `reports/client.md`，再放 `.env`、`config/office.json`、`office/.dev.vars`，跑發佈步驟：67 個工具檔案進公開專案的 `dev`，範圍和金鑰檢查通過，上面四個檔案都沒有帶過去。第二輪在工具檔案裡放一個假的 API 金鑰、刪掉一個工具檔案：刪除有跟著同步，金鑰檢查以 1 結束，流程會停在推送之前。
- **還要注意**：要先設好 token 和 variable，Action 才會跑；沒設 token 時會失敗並說明原因。金鑰檢查是攔下來不推，不是自動遮掉，因為工具檔案裡出現金鑰本身就是要修的錯。commit 訊息只寫工作專案的 commit 短碼，不帶工作專案的 commit 內容。

---

## v0.4.1（2026-12-07）Claude App 顯示「1 plugin failed validation」

### 1. 市集加得進去，但外掛沒通過驗證
- **問題**：v0.4 合併後，在 Claude App 的 Add marketplace 填 `York0503/ai-office-work`，出現「1 plugin failed validation」。
- **怎麼發現**：使用者實際操作時看到的錯誤畫面。
- **原因**：v0.4 的外掛來源是整個專案根目錄，沒有 `.claude-plugin/plugin.json`，agents 指到 `.claude/agents/`，hooks 寫在市集設定裡。Claude Code 接受這種寫法，但 Claude App 和 Cowork 要的是自成一包的外掛：說明文件寫明沒有 `plugin.json` 的外掛只會列給 Claude Code，元件要放在外掛資料夾裡的標準位置。Claude App 沒有顯示更細的原因，這是照文件推斷的。
- **修法**：
  - 新增 `scripts/build_plugin.py`，從專案檔案產生 `plugins/ai-office/`：`.claude-plugin/plugin.json`、`agents/`、`skills/boss/`（老闆規則放在 `references/office-rules.md`）、`hooks/hooks.json`、`scripts/hooks/`、hooks 要讀的設定範本和組織表、README、LICENSE。
  - `marketplace.json` 改成只列 `"source": "./plugins/ai-office"`，不再在市集設定裡寫元件。
  - 拿掉 v0.4 的 `plugin/` 資料夾。
  - 新增「外掛檢查」Action：外掛資料夾沒跟來源對齊就失敗。
- **改了哪些檔案**：`scripts/build_plugin.py`（新）、`plugins/ai-office/`（新，產生的）、`.claude-plugin/marketplace.json`、`.github/workflows/plugin-check.yml`（新）、`plugin/`（刪除）、`README.md`
- **怎麼確認修好**：`claude plugin validate .` 通過；`claude plugin validate plugins/ai-office --profile directory`（Anthropic 外掛目錄的檢查，比市集嚴格）只剩「沒有 icon」的警告；Claude Code 2.1.337 實際安裝後 `plugin details` 顯示 1 個 skill、44 個 agent、14 個 hook 事件；用外掛裡那份 `dispatch_guard.py` 重跑派工模擬，結果和 v0.4 一樣。
- **還要注意**：要等合併後在 Claude App 再加一次市集才能確認。`plugins/**`、`.claude-plugin/**` 不在 `guard.tool_paths` 裡；如果要把外掛也放到公開的 `ai-office`，記得把這兩個路徑加進去。

---

## v0.4（2026-12-07）可以當 Claude 外掛市集安裝

### 1. Claude App 加不進市集
- **問題**：在 Claude App 的 Add marketplace 填 `York0503/ai-office-work`，出現「This repository isn't a marketplace — no manifest found at .claude-plugin/marketplace.json」。
- **怎麼發現**：使用者實際操作時看到的錯誤畫面。
- **原因**：專案只有 `.claude/` 專案設定，沒有外掛市集需要的 `.claude-plugin/marketplace.json`。
- **修法**：
  - 新增 `.claude-plugin/marketplace.json`：市集名稱 `york-ai-office`，裡面一個外掛 `ai-office`，來源是專案根目錄，直接指向現有的 `.claude/agents/*.md`，不搬動檔案。
  - hooks 寫在市集設定裡，只帶 `office_hook.py`（監控）和 `dispatch_guard.py`（派工守門），加 `--plugin` 參數。
  - 外掛的 agent 名稱有 `ai-office:` 前綴，`office_config.role_slug()` 把它換回組織表名稱；`dispatch_guard.py` 和 `office_hook.py` 都先換過再比對、再送出。
  - `office_config.plugin_shadowed()`：專案自己就有同一支 hook 時，外掛那份跳過，避免重複送事件、重複計算派工。
  - 新增 `/ai-office:boss` skill，請 Claude 讀外掛裡的 `CLAUDE.md` 當老闆（外掛不會自動載入 CLAUDE.md）。
- **改了哪些檔案**：`.claude-plugin/marketplace.json`（新）、`plugin/skills/boss/SKILL.md`（新）、`.claude/hooks/office_config.py`、`.claude/hooks/dispatch_guard.py`、`.claude/hooks/office_hook.py`、`README.md`
- **怎麼確認修好**：`claude plugin validate .` 通過；用 Claude Code 2.1.337 實際 `marketplace add` 本機路徑、`plugin install ai-office@york-ai-office`，`plugin details` 顯示 1 個 skill、44 個 agent、14 個 hook 事件。模擬派工：老闆→ai-office:qa-manager 放行、老闆→ai-office:reviewer 擋下、品保經理→審查員放行、品保經理→API 工程師擋下、技術長→Explore 擋下；專案已有 hook 時外掛那份會跳過；沒帶 `--plugin` 的專案 hook 行為不變。
- **還要注意**：
  - `.claude-plugin/` 和 `plugin/` 不在 `guard.tool_paths` 裡，同步工具不會動到它們；但 hooks 的修改屬於工具檔案，要同步回上游 `ai-office`，否則下次同步會被蓋掉。
  - 還沒在雲端對話裡實際派一輪工確認。

---

## v0.3（2026-11-17）第一次實際測試後的修正

第一次在雲端對話實際測試（任務：「請品保經理派審查員檢查 README.md」），監控畫面看得到老闆、品保經理，但發現下面幾個問題。

### 1. 主管和組長派不出人
- **問題**：品保經理沒有派出審查員，自己檢查了 README。
- **怎麼發現**：老闆的交付報告寫著「品保經理說他拿到的工具裡沒有派工功能」；監控畫面的派工樹也只有兩層。
- **原因**：主管和組長的設定檔寫成 `tools: Agent(審查員, 測試工程師…), Read, …`，想限制只能派自己的部屬。官方文件說明這種 `Agent(類型)` 寫法只對用 `claude --agent` 當主對話的 agent 有效；在 subagent 裡要寫 `Agent`，括號裡的清單會被忽略。實際結果是 7 個主管和 5 個組長都拿不到派工工具。
- **修法**：
  - 主管和組長的 `tools` 改成 `Agent, …`。
  - 「只能派自己的部屬」改由新的 `dispatch_guard.py` hook 強制：依照 `office/src/roster.json` 檢查，老闆只能派專案經理和部門主管，主管和組長只能派自己的部屬，派錯就擋下並說明原因。可以用 `guard.enforce_hierarchy` 關掉。
  - 部屬清單下面加一句「只能派上面這幾位；派其他人會被系統擋下」。
- **改了哪些檔案**：`.claude/agents/`（12 個主管和組長）、`.claude/hooks/dispatch_guard.py`（新，取代 `dispatch_limit.py`）、`.claude/hooks/office_config.py`、`.claude/settings.json`、`config/office.example.json`、`config/README.md`
- **怎麼確認修好**：在本機模擬 8 種派工：老闆→品保經理（放行）、老闆→審查員（擋下）、品保經理→審查員（放行）、品保經理→API 工程師（擋下）、技術長→後端組長（放行）、後端組長→API 工程師（放行）、技術長→Explore（擋下）、老闆→Explore（放行），結果全部符合預期。
- **還要注意**：雲端對話要實際再跑一次，確認主管真的派得出人、派工樹出現三層。

### 2. 部屬交回結果被當成使用者的新指令
- **問題**：監控畫面在部屬交回結果時，多開了一輪「你交代的事」，內容是 `<agent-message from="…"> [Subagent hand-back] …`。
- **怎麼發現**：老闆的動作紀錄出現「收到：<agent-message…」。
- **原因**：雲端對話用 SubagentHandback 交回結果時，會觸發一次 `UserPromptSubmit`，畫面和派工上限都把它當成使用者的新指令。
- **修法**：
  - 畫面：認出 `<agent-message`、`<task-notification` 這類系統訊息，歸到交回結果的那位員工名下，不開新的一輪。
  - 派工上限：系統訊息不會讓計數歸零（原本每次有人交回結果，計數就被歸零，上限形同沒用）。
  - 後台：系統訊息不會變成對話標題。
- **改了哪些檔案**：`office/src/dashboard.html`、`.claude/hooks/dispatch_guard.py`、`.claude/hooks/office_config.py`、`office/src/index.js`
- **怎麼確認修好**：本機模擬一輪「老闆→品保經理→審查員」並送出交回訊息：畫面只有 1 輪、派工樹三層、對話標題沒被改掉；上限設 2 時，交回結果後再派會被擋，使用者回覆後才放行。

### 3. 思考摘要沒有出現
- **問題**：老闆和員工的詳細資料裡都沒有「思考摘要」。
- **怎麼發現**：使用者在監控畫面點老闆的詳細資料。
- **原因**：還不確定。可能是雲端對話不會把思考摘要寫進紀錄檔，也可能是紀錄檔的位置或格式不一樣。
- **修法**：先加上診斷。每次有人交回結果或整輪結束時，hook 會多送一筆「診斷」：有沒有找到主對話紀錄檔、找到幾個紀錄檔、幾段思考、其中幾段有內容、幾段是加密的。
- **改了哪些檔案**：`.claude/hooks/office_hook.py`、`office/src/dashboard.html`
- **怎麼確認修好**：本機模擬一段沒有內容的思考，診斷正確顯示「紀錄檔 1 個、思考 1 段（有內容 0 段）」。
- **還要注意**：下次實際測試後看紀錄頁的診斷，再決定怎麼修。

### 4. README 的錯誤（老闆在第一次測試裡找到的）
- **問題**：英文簡介和組織說明少算了專案經理（變成 44 個）；寫「上網查資料的員工都不能改檔案」，其實只有 8 個角色不能改；第一步沒說別人要怎麼取得自己的一份；檔案清單漏了 `session_setup.py`；部署步驟沒說網址在紀錄的哪裡；「寄信」其實是 GitHub 自己寄的失敗通知。
- **修法**：照上面逐項改寫；另外把實際設定時踩到的坑寫進步驟：要先打開一次 Workers & Pages 才有 workers.dev 子網域；Cloudflare 新版 token 介面要選 Developer Platform → Workers → Admin；建議另外開一個 `ai-office` 雲端環境。
- **改了哪些檔案**：`README.md`
- **怎麼確認修好**：逐條對照老闆的檢查報告。

### 5. 第一次部署失敗：沒有 workers.dev 子網域
- **問題**：部署監控後台的 Action 失敗。
- **怎麼發現**：GitHub Actions 的紀錄。
- **原因**：Cloudflare 錯誤代碼 10063：帳號還沒有 workers.dev 子網域，要先在後台打開一次 Workers 頁面才會建立。
- **修法**：使用者打開 Workers & Pages 之後重新部署，成功。README 和 `office/README.md` 補上這一步。
- **改了哪些檔案**：`README.md`、`office/README.md`
- **怎麼確認修好**：重新部署成功，網址 `https://ai-office.<子網域>.workers.dev` 打得開，登入後顯示「還沒有收到任何事件」。

---

## v0.2（2026-11-17）設定集中、保護機制、工具與工作分開

- 私人設定集中到 `config/`，`config/office.json` 不上傳；讀取順序：環境變數 → `config/office.json` → 範本。
- 保護機制：commit 前掃金鑰、送出前遮罩、每輪派工上限、公開專案守門 hook 與 Action。
- 工具和工作分開：公開的 ai-office 只放工具，工作在私人專案裡做；私人專案可以一鍵同步工具更新（開 PR）。
- 監控畫面、示範、手冊都能切換中文／English；畫面輪詢有動才快、沒動放慢、看不到就停。
- MIT 授權。
- **怎麼確認**：本機測過遮罩（4 種假金鑰都沒存進後台）、派工上限、守門 hook（工具檔放行、成果和 `.env.local` 擋下、私人專案不擋）、commit 前檢查、同步工具（只動工具檔案）。

## v0.1（2026-11-16）初版

- 老闆、專案經理、7 個部門主管、5 個組長、31 個員工的設定檔。
- hooks 把每個動作送到 Cloudflare Worker 監控後台；遊戲風監控畫面（辦公室、派工樹、紀錄）。
- 推到 main 自動部署監控後台。
- **怎麼確認**：本機用模擬事件跑過 hooks → 後台 → 畫面整條流程。

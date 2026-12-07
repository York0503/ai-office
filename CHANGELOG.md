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

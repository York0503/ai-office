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

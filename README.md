# AI 辦公室 · AI Office

> **English summary** — A software company made of Claude Code subagents (a boss, a project manager, 7 department heads, 5 team leads and 31 staff, 45 roles in total, each with a role-fitting personality), plus a pixel-art live dashboard that shows who dispatched whom and every action they take. Built for Claude Code **cloud sessions** started from the Claude mobile app, with a Cloudflare Worker backend. Dispatching is guided by the prompts only (no hook blocks it). Monitor events are encrypted where the agent runs, to your public key (X25519 + HKDF-SHA256 + AES-256-GCM, needs the Python `cryptography` package): the hooks hold only the public key, so the agents can't decrypt what they send, and Cloudflare stores only ciphertext. Keep the private key in a password manager with end-to-end encryption. Once you paste it, the dashboard keeps it in that browser (until the tab closes, or for good if you tick "remember"), and every page load reads it again without asking. So whoever can change the dashboard page — Cloudflare itself, anyone who can push to the `main` branch that auto-deploys, or anyone who can use `CLOUDFLARE_API_TOKEN` (including an agent with admin rights that adds a workflow) — can serve a page that quietly takes the stored key. Watch the dashboard on a device other than the one running agents (with cloud sessions, your own computer or phone already is). The monitor is not a complete record: anyone holding the public key and INGEST_TOKEN can forge events (for example a fake "finished") or use up the daily cap, and Cloudflare can drop, reorder or duplicate events without the page noticing. Cloudflare also sees timing, IPs, session ids and exact ciphertext lengths, which reveal plaintext lengths and hint at event types and counts. On Cloudflare's free plan, Workers and Durable Objects have daily request and row-write quotas and a 5 GB storage cap, and events are kept forever unless you set `RETENTION_DAYS`; when our daily cap (429) or a Cloudflare quota (503) is hit, new events are dropped and not resent, while the agents keep working. The dashboard shows today's usage at the top. See the limits and free-plan sections below. Secrets never live in the repo (`config/office.json` is gitignored; cloud values go in your cloud environment's variables and network secrets), outgoing events are scrubbed for keys, and a guard hook plus a GitHub Action stop your work output from landing in this public repo — do real work in a private copy. Agent prompts are in Traditional Chinese; the dashboard and setup guide switch between Chinese and English. See [CHANGELOG.md](CHANGELOG.md) for what changed and why. MIT licensed.

一間由 Claude agent 組成的軟體公司，加上一個看得到「誰派了誰、每個人在做什麼」的遊戲風監控畫面。設計成在 Claude App 的 **Code → 雲端對話**裡用，電腦關機也能跑。監控畫面和設定說明都可以切換中文／English。

## 組織

老闆（主對話）→ 專案經理和 7 個部門主管 → 組長 → 員工，一共 45 個角色：老闆 1、專案經理 1、部門主管 7、組長 5、員工 31。

| 部門 | 主管 | 底下 |
|---|---|---|
| 老闆室 | 專案經理（直屬老闆） | |
| 產品部 | 產品總監 | 需求分析師、使用者研究員、市場研究員 |
| 設計部 | 設計總監 | UX 設計師、UI 設計師 |
| 研發部 | 技術長 | 首席架構師、前端組（前端組長＋Web 前端工程師、行動 App 工程師）、後端組（後端組長＋API 工程師、資料庫工程師、整合工程師）、裝置整合組（裝置組長＋IoT 工程師、機器人工程師） |
| 數據與 AI 部 | AI 長 | AI 研究員、資料分析師、MLOps 工程師、機器學習組（ML 組長＋資料工程師、模型工程師、模型評估工程師）、LLM 應用組（LLM 組長＋提示詞工程師、RAG 工程師、Agent 工程師） |
| 平台部 | 平台主管 | DevOps 工程師、資安工程師 |
| 品保部 | 品保經理 | 審查員、測試工程師、紅隊、查核員 |
| 內容部 | 內容總監 | 技術文件寫手、文案寫手、翻譯 |

- 老闆的工作規則在 `CLAUDE.md`；每個角色的性格、職責、權限在 `.claude/agents/*.md`。
- **派工不設限**：誰派誰、一輪派幾個人，都交給老闆和各主管照 `CLAUDE.md` 和角色說明判斷，沒有 hook 會擋派工（v0.7.0 起拿掉了派工守門）。安全鎖（公開專案守門、commit 前金鑰檢查、敏感檔擋推）照舊。
- **只能看、不能改檔案的 8 個角色**：需求分析師、使用者研究員、市場研究員、AI 研究員、資安工程師、審查員、紅隊、查核員。其他角色（包括測試工程師，他要寫測試檔）都可以改檔案。
- 最深是「老闆 → 技術長 → 組長 → 工程師」，也就是主對話底下三層，`.claude/settings.json` 用 `CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH=3` 明確打開三層。外掛帶不了這個設定，只裝外掛的專案要在自己的 settings.json 加上同一行。

## 工具專案和工作專案分開

這個專案是**公開的工具**。真正交代工作請在**私人的工作專案**裡做，成果才不會被公開。

**如果你是這個專案的擁有者：**
1. 開一個空的**私人**專案（名稱不要叫 `ai-office`，例如 `ai-office-work`），加進 Claude GitHub App 的權限，再把這個專案的內容推過去；或者在這個專案的 Settings 勾選 **Template repository**，用 **Use this template** 建立私人專案。
2. 之後在 Claude App 開雲端對話時，選那個私人專案。
3. 工具有更新時，到私人專案的 **Actions → 同步工具更新 → Run workflow**，它會開一個 PR 讓你看過再合併。員工設定請在工具專案這邊改。

**反過來，在工作專案裡改工具（選用）：** 如果你習慣在私人工作專案裡邊用邊補功能，可以讓工作專案當工具的來源，main 一更新就自動發佈到公開專案：
1. 建一個 fine-grained token，Repository access 只選公開的工具專案，權限 **Contents**、**Pull requests**、**Workflows** 都設 Read and write。少了 Workflows，只要這次有改到 `.github/workflows/` 裡的檔案，GitHub 就會拒絕推送。
2. 在私人工作專案的 Settings → Secrets and variables → Actions：Secrets 加 `OFFICE_PUBLISH_TOKEN`（貼上 token），Variables 加 `OFFICE_PUBLISH_REPO`（例如 `York0503/ai-office`）。要推到 `dev` 以外的分支，再加 `OFFICE_PUBLISH_BRANCH`。
3. 之後工作專案 main 每次更新，「發佈工具到公開專案」會只挑 `guard.tool_paths` 裡、git 有追蹤的檔案推到公開專案的 `dev`，並開 PR 到 `main`。工作成果、`config/office.json`、`.env` 不會帶過去；發現像金鑰的字串就整個停下來，不推。
4. 設了 `OFFICE_PUBLISH_REPO` 之後，「同步工具更新」會自動略過，免得把公開專案的舊版拉回來。

**如果你想自己用一套：** 先 fork 這個專案（或用 Use this template）建立你自己的公開工具專案，名稱用 `ai-office`；如果改了名稱，記得設定 `guard.tool_repo`。之後照上面的步驟建立你的私人工作專案，並把 `sync.upstream_repo` 改成你自己的工具專案。

## 用 Claude 外掛安裝（選用）

這個專案也是一個 Claude 外掛市集（`.claude-plugin/marketplace.json`），外掛在 `plugins/ai-office/`，可以把 44 個角色和監控 hooks 裝到任何專案裡用。

1. Claude App：**Customize → Plugins → Add marketplace** 填 `York0503/ai-office-work`，再安裝 AI Office。Claude Code：`/plugin install ai-office --marketplace York0503/ai-office-work`。
2. 輸入 `/ai-office:start` 打開監控畫面：第一次用會帶你填監控網址、兩個密碼和端對端加密的公鑰（兩把鑰匙怎麼產生見下面「第一次設定」第 3 步），寫進你電腦上的 `~/.claude/ai-office.json`，之後每次都直接用瀏覽器打開「總覽」。它打開的是**這台電腦**的瀏覽器：agent 也在這台電腦跑時，請改用手機或另一台裝置看（原因見「端對端加密的限制」第 2 點）。
3. 用 `/ai-office:boss` 讓 Claude 當老闆接下工作。外掛裡的角色名稱會多一個前綴，例如 `ai-office:cto`；hook 會自動換回組織表的名稱，監控畫面照常運作。

**改了 agents、hooks 或 CLAUDE.md 之後**，執行 `python3 scripts/build_plugin.py` 重新產生 `plugins/ai-office/`，一起 commit。不要直接改 `plugins/ai-office/` 裡的檔案；忘了重新產生時「外掛檢查」Action 會失敗。

和直接在專案裡用的差別：
- `CLAUDE.md` 不會自動載入（外掛不能帶 CLAUDE.md），所以老闆的規則放在 `/ai-office:boss` 這個 skill 裡。
- 外掛不帶 `session_setup.py`（commit 前金鑰檢查）和 `guard_push.py`（公開工具專案守門），這兩個只對這個專案本身有意義。
- 外掛讀不到專案的 `config/office.json`。監控改成讀你電腦上的個人設定檔 `~/.claude/ai-office.json`（Windows 是 `C:\Users\你的帳號\.claude\ai-office.json`），內容：
  ```json
  {"monitor": {"ingest_url": "https://ai-office.你的子網域.workers.dev/ingest", "ingest_token": "<你的 INGEST_TOKEN>", "e2e_pubkey": "AIO-PK1-<你的公鑰>"}}
  ```
  也可以照舊用環境變數 `OFFICE_INGEST_URL`、`OFFICE_INGEST_TOKEN`、`OFFICE_E2E_PUBKEY`。這個檔案只在你自己電腦上，不會上傳。這裡只放**公鑰**（`AIO-PK1-` 開頭）；私鑰（`AIO-SK1-` 開頭）不要放進這個檔案或任何檔案。外掛裝好後產生鑰匙的指令是 `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/hooks/office_open.py" --gen-keys`（請自己在終端機跑，`${CLAUDE_PLUGIN_ROOT}` 換成外掛的安裝資料夾）。
- Agents 和 hooks 只在 Cowork 和 Claude Code 載入，一般聊天只用得到 skill。
- 在已經有 `.claude/hooks/` 的專案（例如這個工作專案）裡同時開著外掛時，外掛的 hooks 會自動讓位，事件不會送兩次。
- 外掛多一支同步的 `office_notice.py` 掛在對話開始：有設監控網址但沒設公鑰（或誤把私鑰放在公鑰的位置）時提示一次（`office_hook.py` 是背景執行，它的輸出你看不到）。

## 檔案

```
CLAUDE.md                        老闆的工作規則
CHANGELOG.md                     修改紀錄：每次修了什麼、為什麼、怎麼確認
.claude-plugin/marketplace.json  Claude 外掛市集設定（外掛名稱 ai-office）
plugins/ai-office/                外掛本體（由 scripts/build_plugin.py 產生，不要直接改）
.claude/agents/                  專案經理、7 個部門主管、5 個組長、31 個員工
.claude/settings.json            hooks 設定 ＋ 打開思考摘要
.claude/hooks/office_hook.py     把事件送到監控後台（送出前遮罩金鑰、用公鑰端對端加密，附思考摘要診斷）
.claude/hooks/office_notice.py   對話開始時，有監控網址卻沒設公鑰就提示一次
.claude/hooks/guard_push.py      公開工具專案的守門員
.claude/hooks/session_setup.py   對話開始時接上 commit 前的金鑰檢查
.claude/hooks/office_config.py   共用：讀設定、遮罩、端對端加密、檔案範圍
.claude/hooks/office_open.py     打開監控畫面、第一次設定、產生兩把鑰匙（--gen-keys）
config/office.example.json       設定範本（會上傳）
config/office.json               你的真實設定（不會上傳）
office/                          監控後台（Cloudflare Worker）和畫面
scripts/                         金鑰檢查、檔案範圍檢查、同步和發佈工具、流程測試（test_office.py）
.githooks/pre-commit             commit 前的金鑰檢查
.github/workflows/               部署、公開專案守門、同步工具、發佈工具
```

## 設定

所有私人和可調整的設定都在 `config/`，說明見 [config/README.md](config/README.md)。讀取順序是**環境變數 → `~/.claude/ai-office.json`（個人設定）→ `config/office.json` → `config/office.example.json`**。雲端對話看不到 `config/office.json`，所以雲端要用的值放在 claude.ai/code 的雲端環境設定裡。

監控網址 `monitor.ingest_url` 和公鑰 `monitor.e2e_pubkey` 是例外：hooks **不讀** repo 裡範本檔（`config/office.example.json`、外掛的 `config/office.example.json`）中的這兩個值，只認環境變數（`OFFICE_INGEST_URL`、`OFFICE_E2E_PUBKEY`）、個人設定檔（`~/.claude/ai-office.json`，或 `OFFICE_CONFIG` 指定的檔案）和不上傳的 `config/office.json`。這樣 agent 改了 repo 裡的範本，也沒辦法把監控資料導到別的網址、改用別人的公鑰。

### 第一次設定

1. **Cloudflare**：註冊免費帳號後，**先打開一次 Workers & Pages**。第一次打開會自動建立你的 `workers.dev` 子網域，沒有它部署會失敗。記下 Account ID。
2. **Cloudflare API Token**：建立 Account API token，權限只勾 **Developer Platform → Workers → Admin**。第一次部署要建立新的 Worker，需要 Admin；部署成功後可以改成 Editor。不要選「Full account and zone access」。
3. **兩組密碼和兩把加密鑰匙**：
   - 產生兩串 30 字以上的隨機英數字（例如在電腦上執行 `openssl rand -hex 24`，或用手冊頁面上的按鈕）：INGEST_TOKEN（hooks 送事件用）和 VIEW_TOKEN（看畫面用）。
   - 端對端加密用一對鑰匙：**自己在終端機**執行 `python3 .claude/hooks/office_open.py --gen-keys`（用外掛安裝時是 `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/hooks/office_open.py" --gen-keys`）。它一次產生一對鑰匙並自我測試，印出公鑰、私鑰和指紋，不寫任何檔案。不要叫 Claude 幫你跑：私鑰會留在對話紀錄裡。
   - **公鑰**（`AIO-PK1-` 加 43 個字元）：給 hooks 加密用，放進雲端環境的環境變數 `OFFICE_E2E_PUBKEY`，或個人設定檔 `~/.claude/ai-office.json` 的 `monitor.e2e_pubkey`。hooks 只有公鑰，加密後自己也解不開。
   - **私鑰**（`AIO-SK1-` 加 86 個字元）：存進有端對端加密的密碼管理器，要看監控時貼到監控畫面解密。貼上後瀏覽器會留著它（不勾「記住這台裝置」留到分頁關閉，勾了一直留），之後每次載入頁面都會自動讀取，詳見下面「端對端加密的限制」。**絕不**放進雲端環境、GitHub、Cloudflare、設定檔或任何檔案（包括 `.claude/settings.json`、`.claude/settings.local.json`）。
   - **指紋**（8 位小寫十六進位字元）：產生時會印出，監控畫面也會顯示；兩邊一樣，才代表公鑰和私鑰是同一對。
   - 監控畫面要在瀏覽器裡解密，需要 Chrome 133、Firefox 130、Safari 17 或更新的版本（WebCrypto 的 X25519）。
4. **GitHub Secrets**（你自己的**私人**專案）：Settings → Secrets and variables → Actions，新增 `CLOUDFLARE_API_TOKEN`、`CLOUDFLARE_ACCOUNT_ID`、`OFFICE_INGEST_TOKEN`、`OFFICE_VIEW_TOKEN`。公開專案預設不部署（「部署監控後台」會顯示略過），真的要從公開專案部署，另外設 repository variable `OFFICE_DEPLOY_PUBLIC` = `true`。同一個 Worker 只讓一個專案部署：每次部署都會用該專案的 secret 覆寫 INGEST_TOKEN、VIEW_TOKEN。
5. **部署**：Actions → 部署監控後台 → Run workflow。跑完打開這次的紀錄，在「部署到 Cloudflare Workers」那一步找到 `https://ai-office.你的子網域.workers.dev`。
6. **雲端環境**：在 claude.ai/code 開新對話的畫面，點訊息框下面的環境選單（☁）→ **New environment**，建一個專用的 `ai-office` 環境：
   - 環境變數：`OFFICE_INGEST_URL=https://ai-office.你的子網域.workers.dev/ingest`
   - 建好之後再打開它的設定，在 **Network secrets** 新增一筆：Allowed websites 填 `ai-office.你的子網域.workers.dev`，Header `Authorization`、前綴 `Bearer`、值是 INGEST_TOKEN
   - 環境變數再加 `OFFICE_E2E_PUBKEY=你的公鑰`（`AIO-PK1-` 開頭；沒有它，雲端對話的監控資料一律不送）。這裡**只放公鑰**，私鑰放進來會被當成沒設並提示。
   - 這個環境請用**只有你自己用的個人環境**，不要用團隊共用的環境：公鑰雖然解不開資料，但拿到它的人可以偽造事件塞進你的監控畫面
7. **工作專案**：照上一段建立私人專案。

### 每次使用

1. 手機打開 Claude App → Code → 開新的雲端對話：環境（☁）選 **ai-office**，Repo 選你的**私人工作專案**，交代事情。
2. 在**跑 agent 以外的裝置**（例如你自己的電腦或手機；agent 跑在 Anthropic 雲端時本來就是這樣）用瀏覽器打開 `https://ai-office.你的子網域.workers.dev/?k=<VIEW_TOKEN>`（第一次之後會記住，可以加到主畫面），從密碼管理器貼上私鑰，確認畫面上的指紋和產生時印出的一樣。「記住這台裝置」不勾，私鑰也會暫存在這個瀏覽器的資料夾，直到分頁關閉；勾了就一直存在這個瀏覽器。右上角可以切換中文／English。
3. 畫面有四頁：**總覽**（最近 24 小時所有對話一次看：每個對話在做什麼、哪些 agent 在工作、哪個在等你回覆）、**辦公室**（照部門看誰在動）、**派工樹**（誰派了誰）、**紀錄**（每個動作，可搜尋）。在總覽點一個對話就會切到它的辦公室畫面；點任何人可以看他接到的任務、動作、思考摘要和交回的成果。
4. **在 Claude 桌面版用**：裝好外掛、建好 `~/.claude/ai-office.json` 之後，在 Code 分頁（或 Cowork）照常交代事情，停在「總覽」就能一邊看。agent 跑在這台電腦上，所以監控畫面請用**手機或另一台裝置**看，不要用同一台電腦、同一個作業系統使用者的瀏覽器（私鑰會寫進瀏覽器的資料夾，agent 讀得到，見「端對端加密的限制」第 2 點）。不是只有 AI 辦公室的角色，其他外掛或內建的 agent（例如 Explore）也會出現，標成「外包」。一般 Chat 分頁沒有 hooks，看不到。

## 保護機制

| 保護 | 做什麼 |
|---|---|
| 設定不上傳 | `config/` 底下除了範本和說明，全部被 `.gitignore` 擋住；`.env`、金鑰檔也一樣 |
| commit 前掃金鑰 | `.githooks/pre-commit` 發現像金鑰的字串（包括 `AIO-SK1-` 開頭的私鑰、帶著 `?k=` 觀看密碼（32 位以上十六進位）的監控網址）或敏感檔案就擋下；`AIO-PK1-` 開頭的公鑰也會被標出來（不算洩漏，但不該放進公開專案）。雲端對話會自動接上；自己電腦執行 `sh scripts/install-git-hooks.sh` |
| 送出前遮罩 | 監控事件裡看起來像金鑰、密碼、token 的字串換成 `***`；`.env`、金鑰檔的內容完全不送 |
| 端對端加密 | 每筆監控事件在你這邊產生一對臨時的 X25519 鑰匙，跟你的公鑰做 X25519，再用 HKDF-SHA256 導出 AES-256-GCM 的金鑰加密後才上傳；只有持有私鑰的監控畫面解得開，hooks 自己也解不開。存在 Cloudflare 的只有時間、對話代號（雜湊）和密文（但 Cloudflare 能換掉監控畫面，見下一段第 3 點）。沒設公鑰或沒有 Python `cryptography` 套件（`python3 -m pip install --user cryptography`）就完全不送，絕不送明文。限制見下一段 |
| 後台防灌爆 | Worker 拒收時間差超過 ±10 分鐘的事件，每個 UTC 日最多收 `DAILY_MAX_EVENTS` 筆、`DAILY_MAX_BYTES` 字元（預設值見 `office/wrangler.toml`，調在免費方案撐得住的範圍；超過回 429），單筆密文最多 32800 字元。監控畫面上方顯示今天用了多少，見下面「Cloudflare 免費方案的上限」 |
| 守門 hook | 在公開工具專案裡，Claude 要推工具以外的檔案時直接擋下 |
| 守門 Action | 公開專案每次有人推上來，檢查檔案範圍和金鑰（包括端對端加密的私鑰）；有問題就失敗，GitHub 會照你的通知設定寄失敗通知 |

### 端對端加密的限制（請一定要看）

加密擋得住偷看資料庫的人，也讓 agent 解不開自己送出的資料；但它**不是**「除了你之外沒人看得到」的保證。做得到和做不到的，老實列在這裡：

1. **agent 讀不到內容**：跑 Claude 的環境裡只有公鑰，hooks 加密後連自己都解不開，同一個環境裡的 agent 也一樣。前提是私鑰從來沒進過這個環境（雲端環境、repo、設定檔、對話紀錄），也沒進過 agent 讀得到的瀏覽器（見第 2 點）。
2. **在跑 agent 以外的裝置看監控**：agent 跑在 Anthropic 雲端、你用自己的電腦或手機看，本來就符合。如果你也在自己電腦上跑 agent（Claude 桌面版、Claude Code），**不要在同一台電腦、同一個作業系統使用者的瀏覽器看**：貼上的私鑰會寫進瀏覽器的資料夾（不勾「記住這台裝置」也會暫存到分頁關閉），用同一個使用者身分跑的 agent 讀得到那個資料夾。
3. **監控畫面可以被換掉，而且不用等你重貼私鑰**：監控畫面每次載入都會自動讀取這個瀏覽器已存的私鑰。只要有人換掉頁面，你下次打開或重新整理時，私鑰就可能被拿走。能換掉頁面的有：
   - 能推到 main 的 agent 或人：`office/` 有變更時「部署監控後台」會自動部署；
   - Cloudflare 本身：頁面由它執行；
   - 拿得到 `CLOUDFLARE_API_TOKEN` 的人，包括有 repo admin 權限、能新增 workflow 讀取 secret 的 agent。如果直接拿 token 從別的地方部署，GitHub 上不會留下紀錄。

   這是已知並接受的風險，維持自動部署。你能做的：不勾「記住這台裝置」（分頁關掉就清掉）；打開 GitHub Actions 的通知，留意「部署監控後台」有沒有不是你發起的執行；懷疑頁面被換過時，按「清除所有私鑰」並重新產生一對鑰匙、換掉公鑰。
4. **監控不是完整紀錄**：
   - 持有公鑰和 INGEST_TOKEN 的人（包括同一個雲端環境裡的 agent）可以偽造事件，例如假裝某個 agent 已經結束、整輪已經做完；也可以灌假事件把每日上限用完，讓真的事件存不進來。
   - Cloudflare 可以刪除、重排、重複事件，監控畫面看不出來。
   - hook 送不出去的事件不會重送（見下面「Cloudflare 免費方案的上限」）。

   畫面上看到的內容不能當成「一定發生過」或「一定沒發生」的證據；要確認 agent 做了什麼，以 Claude 的對話本身和 repo 為準。
5. **Cloudflare 看得到 metadata**：每筆事件的時間、筆數、連線 IP，和對話代號（`sid`：同一個對話的事件相同，所以可以被關聯在一起，但看不出原本的 session_id）。密文長度精確反映明文長度（沒有填充），所以光看長度就能大致推出是哪一種事件、有幾筆。
6. **私鑰怎麼保管**：存在有端對端加密的密碼管理器。看監控時用**沒有安裝任何擴充套件**的瀏覽器設定檔，或用手機的瀏覽器：擴充套件讀得到頁面，也就讀得到解開的內容和私鑰。私鑰掉了，舊資料就解不開；私鑰外洩（或懷疑頁面被換過），就重新產生一對、換掉公鑰。
7. **安全鎖是防呆，不是安全邊界**：守門 hook、commit 前掃描（會抓私鑰格式和帶 `?k=` 的監控網址）、守門 Action 都是為了防止不小心，可以被繞過或關掉。

另外要注意：

- **舊明文刪除後一段時間內可還原**：v0.7.0 部署時會刪掉舊的明文資料表，但 Cloudflare 的 Durable Object 有時間點還原（約 30 天內），這段期間技術上還能還原回來。
- **鑰匙放哪裡**：公鑰放在只有你自己用的個人雲端環境，或 `~/.claude/ai-office.json`；私鑰放密碼管理器，要看監控時貼到監控畫面（貼上後會留在那個瀏覽器，見第 2、3 點），不可放進雲端環境、`.claude/settings*.json`、設定檔或任何檔案。
- **OFFICE_DEBUG**：除錯 log 只記事件類型和例外類別名稱，不記內容。

### Cloudflare 免費方案的上限

監控後台預設跑在 Cloudflare 免費方案。Cloudflare 官方文件寫的免費額度如下（來源：GitHub `cloudflare/cloudflare-docs` 的 production 分支：`src/content/partials/durable-objects/durable-objects-pricing.mdx`、`src/content/docs/durable-objects/platform/pricing.mdx`、`src/content/docs/workers/platform/limits.mdx`；數字可能會變，以官方最新文件為準）：

| 項目 | 免費額度 | 超過時 |
|---|---|---|
| Workers 請求 | 每天 100,000 次 | 回 Error 1027：hooks 送不進來，**監控畫面本身也打不開** |
| Durable Objects 請求 | 每天 100,000 次 | 該類操作直接報錯 |
| Durable Objects 寫入列數（Rows written，SQLite） | 每天 100,000 列，**刪除也算寫入** | 該類操作直接報錯 |
| Durable Objects 讀取列數（Rows read） | 每天 5,000,000 列 | 該類操作直接報錯 |
| SQL 儲存 | 5 GB（整個帳號合計） | 寫入失敗 |

每日額度在 00:00 UTC（台灣時間早上 8 點）重置；我們自己的每日上限也用 UTC 日計算，同一時間歸零。hook 每送一次事件、監控畫面每更新一次，都各算一次 Workers 請求和一次 Durable Objects 請求。

- **每日事件上限為什麼遠小於 10 萬**：每筆事件會寫入好幾列（事件表和它的索引、對話表和它的索引、每日統計），所以一天能存的事件遠少於 10 萬筆。`DAILY_MAX_EVENTS`、`DAILY_MAX_BYTES` 的預設值和怎麼算出來的，見 `office/wrangler.toml` 的註解。
- **監控畫面的更新也吃額度**：以目前的程式，停在「總覽」的分頁有動靜時約每 2 秒、沒動靜時每 6 秒更新一次，另外每 30 秒更新對話列表；其他頁有動靜時每 1.5 秒一次。一個一直有動靜的總覽分頁一天約 4.6 萬次請求，同時開兩三個分頁或裝置就會碰到 10 萬的上限。分頁切到背景或手機螢幕關掉時會停止更新。
- **滿了會怎樣**：
  - 超過我們自己的每日上限：Worker 回 429，那一整包事件都不存。
  - Cloudflare 的額度或儲存用完：寫入失敗，回 503。
  - 兩種都只影響監控紀錄，**agent 不受影響、照常工作**。hook 每包只送一次（最多等 8 秒），失敗就丟掉、不會重送，所以這段時間的事件不會出現在監控畫面上。
  - Workers 請求超過 10 萬（Error 1027）時，連監控畫面都打不開，要等 00:00 UTC 重置。
- **怎麼看用量**：監控畫面上方顯示今天的用量（`/api/sessions`、`/api/overview` 回傳的 `usage` 欄位）。用到 80% 以上變黃色；已滿、被拒收（429）或寫入失敗時變紅色，顯示「今天容量已滿，新紀錄暫停記錄，agent 可能仍在工作」。
- **永久保留遲早會寫滿**：預設永久保留，而 5 GB 是整個帳號合計（同帳號的其他 Durable Objects 也算在內）。可以用「5 GB ÷ 每天實際寫入量」估還能撐幾天；`DAILY_MAX_BYTES` 只算密文字元，資料表和索引還會多佔一些。寫滿後新事件一律寫入失敗（503），直到資料被刪掉。
- **怎麼設 `RETENTION_DAYS`**：只能在 `office/wrangler.toml` 的 `[vars]` 設（在 Cloudflare 後台改的值每次部署會被清掉）。把 `# RETENTION_DAYS = "30"` 那行的 `#` 拿掉，改成你要的天數（只接受正整數字串，寫錯一律當成永久），合併到設了 `CLOUDFLARE_API_TOKEN` 的那個專案的 main，「部署監控後台」會自動重新部署；也可以到 Actions → 部署監控後台 → Run workflow 手動部署。生效後，收到新事件時（同一個實例每 10 分鐘最多一次）會刪掉比設定天數更舊的事件。刪除也算寫入列數，建議一開始就設；累積很久才設，第一次清理會一次刪很多列，可能吃掉當天大部分的寫入額度。

### 已定案的事

- **不做 GitHub 分支保護或權限保護**：免費方案的私人 repo 不支援分支保護，而且 agent 本來就有 admin 權限，設了也擋不住。換頁的風險照上面第 3 點處理。
- **INGEST_TOKEN 留在雲端環境裡**：agent 讀得到（至少用得到）它。它只能送事件進來，不能讀監控資料；拿它偽造或灌爆的風險見上面第 4 點。
- **評估後決定不做**：私鑰改存 IndexedDB、事件序號（偵測刪除和重排）、密文長度填充（藏住長度）、改部署流程、改 hook 用 curl 帶 token 的方式。上面列的風險就是不做這些的代價。

## 要知道的事

- **用量**：部門越多、工作越大，叫動的人越多。雲端對話的用量算在你的 Claude 方案額度裡。
- **思考**：官方 hooks 不提供思考內容。這裡開了 `showThinkingSummaries`，並試著從對話紀錄檔讀出「思考摘要」；紀錄檔格式不是公開規格。紀錄頁的「診斷」事件會顯示找到幾段思考、其中幾段有內容，讀不到時可以從這裡查原因。原始完整思考任何方式都拿不到。
- **觀看密碼**：帶 `?k=` 的網址會留在瀏覽器紀錄裡，不要分享，也不要寫進 repo（commit 前的金鑰檢查會擋下帶 `?k=` 的監控網址）。外洩時改 GitHub Secret `OFFICE_VIEW_TOKEN` 再重新部署一次就換掉了。觀看密碼只擋得住「打開頁面」，內容要靠私鑰才解得開。
- **隱私**：監控資料端對端加密後存在你自己的 Cloudflare 帳號，存在那裡的只有密文；但 Cloudflare 能換掉監控畫面，也看得到 metadata，見上面「端對端加密的限制」。每個欄位截到 1500 字以內。預設永久保留，要自動刪舊資料就在 `office/wrangler.toml` 設 `RETENTION_DAYS`，做法見上面「Cloudflare 免費方案的上限」。私鑰掉了，舊資料就解不開。
- **網頁上的惡意指令**：查資料的員工可能讀到藏了指令的網頁。負責研究和檢查的 8 個角色只能看、不能改；但工程師和組長也能上網，而且可以改檔案，所以要靠守門 hook 和品保把關，風險不是零。
- **守門的限制**：守門 hook 只攔得住 Claude；守門 Action 是事後提醒。真正的保證是：工作只在私人專案裡做。
- **免費額度**：監控畫面有動時更新得快（總覽約 2 秒、其他頁 1.5 秒）、沒動時放慢到 6 秒、看不到時停止，避免用掉 Cloudflare 免費方案的請求數；不用時請關掉分頁，不要同時開很多個。上限和滿了會怎樣，見上面「Cloudflare 免費方案的上限」。

## 流程測試

改了 hooks、agents、組織表或腳本之後，執行 `python3 scripts/test_office.py`。需要 Python 和 `cryptography` 套件（hooks 加密要用，`python3 -m pip install --user cryptography`），約 15 秒跑完；「外掛檢查」Action 每次推送也會跑。它會檢查組織表、角色設定檔和 CLAUDE.md 對得起來，並實際餵 JSON 給每支 hook，確認派工不會被 hook 擋、金鑰遮罩、端對端加密（送出的只有密文）、公開專案守門和同步發佈都照設計運作。監控後台另有 `node office/test/worker_test.mjs`（要 Node 22 以上，先在 `office/` 執行 `npm ci`）；Python 和瀏覽器加解密互通、監控畫面的測試是 `node office/test/interop_test.mjs`、`node office/test/dashboard_test.mjs`，另外需要 Node 版的 `playwright` 和 Chromium。

## 修改紀錄

所有修正都記在 [CHANGELOG.md](CHANGELOG.md)，每一筆寫清楚：**問題、怎麼發現、原因、修法、改了哪些檔案、怎麼確認修好**。之後如果又出錯，先從這裡找最近改過哪裡。改工具時請照同樣格式記一筆。

## 在自己電腦上測監控後台

```bash
cd office
npm install
printf 'INGEST_TOKEN=test\nVIEW_TOKEN=test\n' > .dev.vars
npx wrangler dev
# 先打開 http://127.0.0.1:8787/?k=test 登入，再打開 http://127.0.0.1:8787/?demo=1 看示範
```

## 授權

[MIT](LICENSE)

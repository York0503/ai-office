#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""AI 辦公室流程測試：Python 標準庫加上 cryptography 套件（hooks 加密要用）。

  python3 scripts/test_office.py        全部跑
  python3 scripts/test_office.py -v     列出每一項

每一支 hook 和腳本都當成黑盒子跑：餵它 Claude Code 會給的 JSON，看它的輸出和副作用。
專案本身和外掛（plugins/ai-office）兩份 hooks 都測。
"""
import http.server
import importlib.util
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import uuid
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
HOOKS = ROOT / ".claude" / "hooks"
PLUGIN = ROOT / "plugins" / "ai-office"
PLUGIN_HOOKS = PLUGIN / "scripts" / "hooks"
ROSTER = json.loads((ROOT / "office" / "src" / "roster.json").read_text(encoding="utf-8"))
ROLES = {r["slug"]: r for r in ROSTER["roles"]}
CHILDREN = {s: sorted(r["slug"] for r in ROSTER["roles"] if r.get("parent") == s) for s in ROLES}
READ_ONLY = {"requirements-analyst", "user-researcher", "market-researcher", "ai-researcher",
             "security-engineer", "reviewer", "red-team", "fact-checker"}
# 一支假的金鑰（GitHub token 的格式），只在測試裡出現；拆開寫，免得 commit 檢查擋到這個檔案
FAKE_KEY = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"
INGEST = "tok-for-" + "tests-123456"
CLEAN_ENV = {k: v for k, v in os.environ.items()
             if not k.startswith(("OFFICE_", "CLAUDE_PROJECT_DIR", "CLAUDE_PLUGIN_ROOT", "CLAUDE_CODE_ENTRYPOINT"))}
# 不要讀到跑測試的人自己的 ~/.claude/ai-office.json，免得測試資料送到真的監控後台
CLEAN_ENV["OFFICE_CONFIG"] = os.devnull
sys.path.insert(0, str(HOOKS))
import office_config as oc  # noqa: E402

# 跑測試的人自己的監控設定不能影響這支測試（也免得測試資料送到真的監控後台）
for _name in ("OFFICE_INGEST_URL", "OFFICE_INGEST_TOKEN", "OFFICE_E2E_PUBKEY"):
    os.environ.pop(_name, None)

# 端對端加密的測試鑰匙：每次跑測試隨機產生一對，不寫進任何檔案。
# hook 端只拿得到公鑰（E2E_ENV）；私鑰只有這支測試（扮演使用者的瀏覽器）用來確認解得開。
E2E_PRIV, E2E_PUB = oc.e2e_generate_keypair()
E2E_D, E2E_PUBRAW = oc.parse_e2e_privkey(E2E_PRIV)
E2E_ENV = {"OFFICE_E2E_PUBKEY": E2E_PUB}
WIRE_SID = re.compile(r"^[0-9a-f]{32}$")
WIRE_BLOB = re.compile(r"^[A-Za-z0-9_-]+$")


def run(script, payload=None, args=(), env=None, cwd=None):
    e = dict(CLEAN_ENV, **(env or {}))
    r = subprocess.run([sys.executable, str(script), *args], input=json.dumps(payload or {}),
                       capture_output=True, text=True, env=e, cwd=cwd, timeout=60)
    return r


def frontmatter(path):
    text = path.read_text(encoding="utf-8")
    m = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    out = {}
    for line in m.group(1).splitlines():
        k, _, v = line.partition(":")
        out[k.strip()] = v.strip()
    return out, text[m.end():]


def tools_of(fm):
    split = lambda s: {x.strip() for x in s.split(",") if x.strip()}
    return split(fm.get("tools", "")), split(fm.get("disallowedTools", ""))


# ---------------------------------------------------------------- 組織表

class Organization(unittest.TestCase):
    """組織表（roster.json）、角色設定檔、CLAUDE.md 三邊要對得起來。"""

    def test_45_roles_one_boss(self):
        self.assertEqual(len(ROLES), 45)
        self.assertEqual([s for s, r in ROLES.items() if not r.get("parent")], ["boss"])
        for s, r in ROLES.items():
            if r.get("parent"):
                self.assertIn(r["parent"], ROLES, s)

    def test_every_role_has_an_agent_file_and_vice_versa(self):
        files = {p.stem for p in (ROOT / ".claude" / "agents").glob("*.md")}
        self.assertEqual(files, set(ROLES) - {"boss"})
        for p in (ROOT / ".claude" / "agents").glob("*.md"):
            fm, _ = frontmatter(p)
            self.assertEqual(fm.get("name"), p.stem, p.name)
            self.assertTrue(fm.get("description"), p.name)

    def test_only_roles_with_staff_can_dispatch(self):
        for slug in set(ROLES) - {"boss"}:
            fm, _ = frontmatter(ROOT / ".claude" / "agents" / f"{slug}.md")
            allow, deny = tools_of(fm)
            can = ("Agent" in allow) if allow else ("Agent" not in deny)
            self.assertEqual(can, bool(CHILDREN[slug]), f"{slug} 能不能派工跟有沒有部屬不一致")

    def test_read_only_roles_cannot_edit(self):
        for slug in set(ROLES) - {"boss"}:
            fm, _ = frontmatter(ROOT / ".claude" / "agents" / f"{slug}.md")
            allow, deny = tools_of(fm)
            can_write = ("Write" in allow) if allow else ("Write" not in deny)
            if slug in READ_ONLY:
                self.assertFalse(can_write, f"{slug} 應該只能看")
                self.assertIn("Edit", deny | (set() if allow else {"Edit"}), slug)

    def test_agent_files_list_exactly_their_staff(self):
        for slug, kids in CHILDREN.items():
            if slug == "boss" or not kids:
                continue
            _, body = frontmatter(ROOT / ".claude" / "agents" / f"{slug}.md")
            parts = re.split(r"## 你的(?:部屬|組員)\n", body)
            self.assertEqual(len(parts), 2, f"{slug} 沒有「你的部屬／你的組員」段落")
            section = parts[1].split("\n## ", 1)[0]
            listed = sorted(set(re.findall(r"（([a-z-]+)）", section)))
            self.assertEqual(listed, kids, f"{slug} 的「你的部屬」跟組織表不一致")

    def test_claude_md_table_matches_roster(self):
        text = (ROOT / "CLAUDE.md").read_text(encoding="utf-8")
        heads = sorted(re.findall(r"^\|[^|]+\|[^|]*（`([a-z-]+)`）", text, re.M))
        self.assertEqual(heads, CHILDREN["boss"])


# ---------------------------------------------------------------- 派工不設限

def hook_groups(event):
    """回傳 [(設定來源, 掛載群組, 變數名稱, 根目錄)]：專案 settings.json 和外掛 hooks.json 兩份。"""
    settings = json.loads((ROOT / ".claude" / "settings.json").read_text(encoding="utf-8"))
    plugin = json.loads((PLUGIN / "hooks" / "hooks.json").read_text(encoding="utf-8"))
    out = []
    for name, cfg, var, base in (("settings.json", settings, "CLAUDE_PROJECT_DIR", ROOT),
                                 ("hooks.json", plugin, "CLAUDE_PLUGIN_ROOT", PLUGIN)):
        for g in cfg["hooks"].get(event, []):
            out.append((name, g, var, base))
    return out


class NoDispatchLimit(unittest.TestCase):
    """派工限制已經拿掉：沒有任何 hook 會擋 Agent / Task，連派 50 個也一樣。安全鎖（guard_push）照舊。"""

    def test_dispatch_guard_is_gone(self):
        self.assertFalse((HOOKS / "dispatch_guard.py").exists())
        self.assertFalse((PLUGIN_HOOKS / "dispatch_guard.py").exists())
        for event in ("UserPromptSubmit", "PreToolUse", "SubagentStart"):
            for name, g, _, _ in hook_groups(event):
                for h in g["hooks"]:
                    self.assertNotIn("dispatch_guard", h["command"], name)

    def test_no_blocking_hook_matches_agent(self):
        # 會擋人的只能是同步 hook；跟 Agent / Task 有關的同步 hook 一個都不能有
        for event in ("UserPromptSubmit", "PreToolUse", "SubagentStart"):
            for name, g, _, _ in hook_groups(event):
                m = g.get("matcher") or ""
                hits_agent = (not m) or m == "*" or re.fullmatch(m, "Agent") or re.fullmatch(m, "Task")
                if event != "PreToolUse" or hits_agent:
                    for h in g["hooks"]:
                        self.assertTrue(h.get("async"), f"{name} {event} 有會擋派工的同步 hook：{h['command']}")

    def test_fifty_dispatches_are_never_blocked(self):
        sid = f"s-{uuid.uuid4().hex}"
        for name, g, var, base in hook_groups("PreToolUse"):
            m = g.get("matcher") or ""
            if m and not re.fullmatch(m, "Agent"):
                continue
            for h in g["hooks"]:
                for i in range(50):
                    payload = {"hook_event_name": "PreToolUse", "session_id": sid, "tool_name": "Agent",
                               "tool_input": {"subagent_type": "ai-office:api-engineer" if i % 2 else "api-engineer",
                                              "description": f"第 {i} 個", "prompt": "測試"}}
                    r = subprocess.run(["bash", "-c", h["command"]], input=json.dumps(payload),
                                       capture_output=True, text=True, timeout=60,
                                       env=dict(CLEAN_ENV, **{var: str(base)}))
                    self.assertEqual(r.returncode, 0, f"{name} 第 {i} 次：{r.stderr}")
                    self.assertNotIn("deny", r.stdout, f"{name} 第 {i} 次被擋")

    def test_template_has_no_dispatch_settings(self):
        tpl = json.loads((ROOT / "config" / "office.example.json").read_text(encoding="utf-8"))
        self.assertNotIn("limits", tpl)
        self.assertNotIn("enforce_hierarchy", tpl.get("guard", {}))


# ---------------------------------------------------------------- 監控事件

def open_wire(body, d=E2E_D, pub=E2E_PUBRAW):
    """用私鑰把線上收到的密文解回事件，同時檢查格式：每筆只有 ts/sid/blob，sid 是原始 session_id 的雜湊。"""
    events = []
    for w in body.get("events", []):
        assert set(w) == {"ts", "sid", "blob"}, w.keys()
        assert isinstance(w["ts"], int) and w["ts"] > 0
        assert WIRE_SID.match(w["sid"]) and WIRE_BLOB.match(w["blob"]) and len(w["blob"]) <= oc.E2E_MAX_BLOB
        plain = oc.e2e_decrypt(d, pub, w["sid"], w["ts"], w["blob"])
        assert plain is not None, "解不開"
        ev = json.loads(plain.decode("utf-8"))
        assert oc.e2e_sid_hash(pub, ev.get("session_id") or "unknown") == w["sid"]
        events.append(ev)
    return {"events": events}


class Collector(http.server.BaseHTTPRequestHandler):
    """假的監控後台：收下 hook 送來的原始 body（raw），並用測試私鑰解開（got）。"""
    got = []
    raw = []
    agents = []

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        Collector.raw.append(body)
        Collector.agents.append(self.headers.get("User-Agent"))
        try:
            opened = open_wire(json.loads(body))
        except Exception as e:  # 格式不對或解不開：讓測試看得到
            opened = {"error": repr(e)}
        Collector.got.append((self.headers.get("Authorization"), opened))
        self.send_response(200)
        self.end_headers()

    @staticmethod
    def reset():
        Collector.got, Collector.raw, Collector.agents = [], [], []

    def log_message(self, *a):
        pass


class OfficeHook(unittest.TestCase):
    """office_hook.py：事件送到監控後台，送出前遮罩金鑰、敏感檔案不送內容。"""

    hooks = HOOKS
    args = ()

    @classmethod
    def setUpClass(cls):
        cls.srv = http.server.HTTPServer(("127.0.0.1", 0), Collector)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.srv.server_port}/ingest"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def send(self, payload, url=True, key=True):
        Collector.reset()
        env = {"OFFICE_INGEST_URL": self.url, "OFFICE_INGEST_TOKEN": INGEST} if url else {}
        if key:
            env.update(E2E_ENV)
        r = run(self.hooks / "office_hook.py", payload, self.args, env)
        self.assertEqual((r.returncode, r.stdout), (0, ""))
        return Collector.got

    def test_sends_event_with_token(self):
        got = self.send({"hook_event_name": "SubagentStart", "session_id": "s1",
                         "agent_id": "a1", "agent_type": "cto"})
        self.assertEqual(len(got), 1)
        auth, body = got[0]
        self.assertEqual(auth, "Bearer " + INGEST)
        self.assertEqual(body["events"][0]["hook_event_name"], "SubagentStart")
        self.assertEqual(body["events"][0]["agent_type"], "cto")

    def test_personal_config_file_is_read(self):
        # 外掛讀不到專案的 config/office.json，改讀 ~/.claude/ai-office.json（可用 OFFICE_CONFIG 指定）
        with tempfile.TemporaryDirectory() as d:
            cfg = pathlib.Path(d) / "ai-office.json"
            cfg.write_text(json.dumps({"monitor": {"ingest_url": self.url, "ingest_token": INGEST,
                                                   "e2e_pubkey": E2E_PUB}}))
            Collector.reset()
            r = run(self.hooks / "office_hook.py", {"hook_event_name": "Stop", "session_id": "s1"},
                    self.args, {"OFFICE_CONFIG": str(cfg)})
            self.assertEqual(r.returncode, 0)
            self.assertEqual(len(Collector.got), 1)
            self.assertEqual(Collector.got[0][0], "Bearer " + INGEST)

    def test_personal_config_in_home_folder(self):
        with tempfile.TemporaryDirectory() as home:
            (pathlib.Path(home) / ".claude").mkdir()
            (pathlib.Path(home) / ".claude" / "ai-office.json").write_text(
                json.dumps({"monitor": {"ingest_url": self.url, "ingest_token": INGEST, "e2e_pubkey": E2E_PUB}}))
            Collector.reset()
            env = {"HOME": home, "OFFICE_CONFIG": ""}
            run(self.hooks / "office_hook.py", {"hook_event_name": "Stop", "session_id": "s1"}, self.args, env)
            self.assertEqual(len(Collector.got), 1)

    def test_event_says_where_it_came_from(self):
        Collector.reset()
        env = {"OFFICE_INGEST_URL": self.url, "OFFICE_INGEST_TOKEN": INGEST, "CLAUDE_CODE_ENTRYPOINT": "claude-desktop",
               **E2E_ENV}
        run(self.hooks / "office_hook.py", {"hook_event_name": "Stop", "session_id": "s1"}, self.args, env)
        ev = Collector.got[0][1]["events"][0]
        self.assertEqual((ev["source"], ev["client"]), ("claude", "claude-desktop"))

    def test_nothing_sent_without_url(self):
        self.assertEqual(self.send({"hook_event_name": "Stop", "session_id": "s1"}, url=False), [])

    def test_secrets_are_masked(self):
        got = self.send({"hook_event_name": "PreToolUse", "session_id": "s1", "tool_name": "Bash",
                         "tool_input": {"command": f"curl -H 'Authorization: Bearer {FAKE_KEY}' x; echo {INGEST}"}})
        text = json.dumps(got, ensure_ascii=False)
        self.assertNotIn(FAKE_KEY, text)
        self.assertNotIn(INGEST, json.dumps(got[0][1], ensure_ascii=False))

    def test_sensitive_file_content_is_dropped(self):
        got = self.send({"hook_event_name": "PreToolUse", "session_id": "s1", "tool_name": "Write",
                         "tool_input": {"file_path": "/x/.env", "content": "DB=hello-world-plain"}})
        ev = got[0][1]["events"][0]
        self.assertTrue(ev["sensitive_file"])
        self.assertNotIn("hello-world-plain", json.dumps(ev, ensure_ascii=False))

    def test_plugin_prefix_is_stripped(self):
        got = self.send({"hook_event_name": "PreToolUse", "session_id": "s1", "tool_name": "Agent",
                         "agent_id": "a1", "agent_type": "ai-office:cto",
                         "tool_input": {"subagent_type": "ai-office:backend-lead"}})
        ev = got[0][1]["events"][0]
        self.assertEqual((ev["agent_type"], ev["tool_input"]["subagent_type"]), ("cto", "backend-lead"))

    def test_huge_event_is_trimmed(self):
        got = self.send({"hook_event_name": "PostToolUse", "session_id": "s1", "tool_name": "Read",
                         "tool_response": "字" * 200000})
        self.assertLess(len(json.dumps(got[0][1], ensure_ascii=False).encode()), 30000)

    def test_thinking_summaries_are_read_from_transcript(self):
        with tempfile.TemporaryDirectory() as d:
            tp = pathlib.Path(d) / f"{uuid.uuid4().hex}.jsonl"
            tp.write_text(json.dumps({"type": "assistant", "message": {"content": [
                {"type": "thinking", "thinking": "先派技術長"}]}}, ensure_ascii=False) + "\n")
            got = self.send({"hook_event_name": "Stop", "session_id": f"s-{uuid.uuid4().hex}",
                             "transcript_path": str(tp)})
            kinds = [e["hook_event_name"] for e in got[0][1]["events"]]
            self.assertEqual(kinds, ["Stop", "Thinking", "Diag"])
            self.assertEqual(got[0][1]["events"][1]["text"], "先派技術長")


    def test_sends_only_ciphertext(self):
        # 攔下實際送出的 body：任何明文片段（長度 6 以上）都不能出現，每筆只有 ts/sid/blob
        sid = f"sess-{uuid.uuid4()}"
        secrets_ = {
            "prompt": "請幫我把客戶名單整理成報表 quarterly-revenue-confidential",
            "command": "grep -rn launch-codes /srv/project-zeta/data",
            "file_path": "/Users/someone/projects/zeta-secret/plan.md",
            "cwd": "/Users/someone/projects/zeta-secret",
            "session_id": sid,
            "agent_type": "backend-lead",
        }
        Collector.reset()
        for payload in (
            {"hook_event_name": "UserPromptSubmit", "session_id": sid, "cwd": secrets_["cwd"], "prompt": secrets_["prompt"]},
            {"hook_event_name": "PreToolUse", "session_id": sid, "cwd": secrets_["cwd"], "tool_name": "Bash",
             "agent_id": "agent-xyz-123456", "agent_type": secrets_["agent_type"],
             "tool_input": {"command": secrets_["command"]}},
            {"hook_event_name": "PostToolUse", "session_id": sid, "cwd": secrets_["cwd"], "tool_name": "Read",
             "tool_input": {"file_path": secrets_["file_path"]}, "tool_response": "內容 project-zeta"},
        ):
            env = {"OFFICE_INGEST_URL": self.url, "OFFICE_INGEST_TOKEN": INGEST, **E2E_ENV}
            r = run(self.hooks / "office_hook.py", payload, self.args, env)
            self.assertEqual(r.returncode, 0)
        self.assertEqual(len(Collector.raw), 3)
        for raw in Collector.raw:
            text = raw.decode("utf-8")
            body = json.loads(text)
            for w in body["events"]:
                self.assertEqual(set(w), {"ts", "sid", "blob"})
                self.assertRegex(w["sid"], WIRE_SID)
                self.assertRegex(w["blob"], WIRE_BLOB)
            for name, value in list(secrets_.items()) + [("agent_id", "agent-xyz-123456")]:
                for i in range(len(value) - 5):
                    piece = value[i:i + 6]
                    self.assertNotIn(piece, text, f"{name} 的片段 {piece!r} 出現在送出的資料裡")
            for k in ("hook_event_name", "session_id", "prompt", "tool_input", "cwd", "UserPromptSubmit"):
                self.assertNotIn(k, text)
        # 用私鑰解開後，內容是完整的
        evs = [e for _, b in Collector.got for e in b["events"]]
        self.assertEqual(evs[0]["prompt"], secrets_["prompt"])
        self.assertEqual(evs[1]["tool_input"]["command"], secrets_["command"])
        self.assertEqual(evs[2]["cwd"], secrets_["cwd"])
        self.assertEqual(set(Collector.agents), {oc.USER_AGENT})

    def test_nothing_sent_without_key(self):
        self.assertEqual(self.send({"hook_event_name": "Stop", "session_id": "s1"}, key=False), [])
        bad = {"格式不對": "abc123", "私鑰貼進公鑰設定": E2E_PRIV, "前綴小寫": E2E_PUB.lower(),
               "U+00A0 包住": "\u00a0" + E2E_PUB + "\u00a0", "U+3000 包住": "\u3000" + E2E_PUB}
        for label, value in bad.items():
            Collector.reset()
            env = {"OFFICE_INGEST_URL": self.url, "OFFICE_INGEST_TOKEN": INGEST, "OFFICE_E2E_PUBKEY": value}
            r = run(self.hooks / "office_hook.py", {"hook_event_name": "Stop", "session_id": "s1"}, self.args, env)
            self.assertEqual((r.returncode, r.stdout), (0, ""), label)
            self.assertEqual(Collector.raw, [], f"{label}：要當作沒設，一個 byte 都不送")


    def test_lone_surrogate_event_is_sent(self):
        # 單獨的 surrogate（JSON 裡的 "\ud83d"）以前會讓 encode 失敗、整筆被丟；現在換成 "?" 照送
        got = self.send({"hook_event_name": "UserPromptSubmit", "session_id": "s1",
                         "prompt": "半個 emoji \ud83d 之後 surrogate-marker-xyz"})
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0][1]["events"][0]["prompt"], "半個 emoji ? 之後 surrogate-marker-xyz")

    def test_debug_log_has_no_content(self):
        # OFFICE_DEBUG=1 時的 log 不加密，裡面不能出現 prompt、路徑或例外的 repr
        marker = "debug-leak-marker-" + uuid.uuid4().hex[:8]
        with tempfile.TemporaryDirectory() as tmp:
            secret_dir = pathlib.Path(tmp) / ("dir-" + marker)
            secret_dir.mkdir()
            (secret_dir / "x").write_text("x")  # 讓資料夾大小 > 0，讀 transcript 時會丟 IsADirectoryError（帶路徑）
            env = {"OFFICE_INGEST_URL": self.url, "OFFICE_INGEST_TOKEN": INGEST, "OFFICE_DEBUG": "1",
                   "TMPDIR": tmp, "TEMP": tmp, "TMP": tmp, **E2E_ENV}
            Collector.reset()
            for payload in (
                {"hook_event_name": "UserPromptSubmit", "session_id": "s1", "prompt": marker + " \ud83d"},
                {"hook_event_name": "Stop", "session_id": "s-" + marker, "transcript_path": str(secret_dir),
                 "prompt": marker},
            ):
                r = run(self.hooks / "office_hook.py", payload, self.args, env)
                self.assertEqual((r.returncode, r.stdout), (0, ""))
            log = (pathlib.Path(tmp) / "ai-office-debug.log").read_text(encoding="utf-8")
        self.assertIn("sent 1 UserPromptSubmit", log)
        self.assertNotIn(marker, log)
        self.assertNotIn("surrogate", log)
        self.assertEqual(len(Collector.raw), 2, "兩筆都要照送")

    def test_debug_calls_never_format_content(self):
        src = (self.hooks / "office_hook.py").read_text(encoding="utf-8")
        calls = re.findall(r"\bdebug\((.*)\)\s*$", src, re.M)
        self.assertGreaterEqual(len(calls), 3)
        for c in calls:
            self.assertNotRegex(c, r"!r|\{e\}|str\(e\)|repr\(|\{inp|\{ev|\{raw|\{text", c)


class PluginOfficeHook(OfficeHook):
    hooks = PLUGIN_HOOKS
    args = ("--plugin",)


class PickyCloudflare(http.server.BaseHTTPRequestHandler):
    """模擬 Cloudflare：Python 預設的 User-Agent 會被擋 403；路徑 /proxy 模擬雲端環境的網路設定擋下。"""

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if self.path.startswith("/proxy"):
            self.send_response(403)
            self.send_header("X-Proxy-Error", "connect_rejected")
            self.end_headers()
            return
        ok = "Python-urllib" not in (self.headers.get("User-Agent") or "")
        self.send_response(200 if ok else 403)
        self.end_headers()
        self.wfile.write(b'{"ok":true,"n":0}' if ok else b"error code: 1010")

    def log_message(self, *a):
        pass


class OfficeOpen(OfficeHook):
    """office_open.py（/ai-office 技能）：檢查設定和連線、寫個人設定檔，密碼不印出來。"""

    def open_(self, args=(), env=None, key=True):
        e = {"OFFICE_CONFIG": str(self.cfg)}
        if key:
            e.update(E2E_ENV)
        e.update(env or {})
        return run(PLUGIN_HOOKS / "office_open.py", None, ("--no-open", *args), e)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = pathlib.Path(self.tmp.name) / "sub" / "ai-office.json"

    def tearDown(self):
        self.tmp.cleanup()

    def test_not_configured(self):
        r = self.open_()
        self.assertEqual(r.stdout.splitlines()[0], "NOT_CONFIGURED")

    def test_setup_writes_personal_config_and_checks(self):
        Collector.reset()
        base = self.url[: -len("/ingest")]
        r = self.open_(("--setup", "--url", base + "/"), {"OFFICE_SETUP_INGEST": INGEST, "OFFICE_SETUP_VIEW": "view-" + "pass-123456"})
        self.assertEqual(r.stdout.splitlines()[0], "OK", r.stdout + r.stderr)
        saved = json.loads(self.cfg.read_text(encoding="utf-8"))["monitor"]
        self.assertEqual((saved["ingest_url"], saved["ingest_token"]), (self.url, INGEST))
        self.assertNotIn(INGEST, r.stdout)
        self.assertNotIn("pass-123456", r.stdout)
        # 只送一包空的事件驗證密碼，不會在畫面上多一個假對話
        self.assertEqual(Collector.got, [("Bearer " + INGEST, {"events": []})])
        # Cloudflare 會擋 urllib 預設的 User-Agent（error 1010），要帶明確的名稱
        self.assertEqual(Collector.agents, [oc.USER_AGENT])

    def test_no_key_stops_before_network(self):
        self.cfg.parent.mkdir(parents=True)
        self.cfg.write_text(json.dumps({"monitor": {"ingest_url": self.url, "ingest_token": INGEST}}))
        Collector.reset()
        r = self.open_(key=False)
        self.assertEqual(r.stdout.splitlines()[0], "NO_KEY", r.stdout)
        self.assertEqual(Collector.raw, [])

    def test_setup_can_store_e2e_pubkey(self):
        base = self.url[: -len("/ingest")]
        r = self.open_(("--setup", "--url", base), {"OFFICE_SETUP_INGEST": INGEST, "OFFICE_SETUP_E2E": E2E_PUB + "\n"},
                       key=False)
        self.assertEqual(r.stdout.splitlines()[0], "OK", r.stdout + r.stderr)
        saved = json.loads(self.cfg.read_text(encoding="utf-8"))["monitor"]
        self.assertEqual(saved["e2e_pubkey"], E2E_PUB)
        self.assertNotIn("e2e_key", saved)
        self.assertNotIn(E2E_PUB, r.stdout)
        bad = self.open_(("--setup", "--url", base), {"OFFICE_SETUP_INGEST": INGEST, "OFFICE_SETUP_E2E": "short"}, key=False)
        self.assertEqual(bad.stdout.splitlines()[0], "SETUP_ERROR")

    def test_setup_rejects_private_key(self):
        # 私鑰貼進 OFFICE_SETUP_E2E：拒絕、說明這是私鑰、設定檔完全不寫、私鑰不印出來
        base = self.url[: -len("/ingest")]
        for value in (E2E_PRIV, "  " + E2E_PRIV + "\n", "AIO-SK1-tooshort"):
            r = self.open_(("--setup", "--url", base), {"OFFICE_SETUP_INGEST": INGEST, "OFFICE_SETUP_E2E": value},
                           key=False)
            self.assertEqual(r.stdout.splitlines()[0], "SETUP_ERROR", r.stdout)
            self.assertIn("這是私鑰", r.stdout)
            self.assertNotIn(E2E_PRIV, r.stdout + r.stderr)
            self.assertNotIn(E2E_PRIV[8:], r.stdout + r.stderr)
            self.assertFalse(self.cfg.exists(), "收到私鑰時設定檔不能寫入")

    def test_private_key_in_pubkey_env_is_refused(self):
        self.cfg.parent.mkdir(parents=True)
        self.cfg.write_text(json.dumps({"monitor": {"ingest_url": self.url, "ingest_token": INGEST}}))
        Collector.reset()
        r = self.open_(env={"OFFICE_E2E_PUBKEY": E2E_PRIV}, key=False)
        self.assertEqual(r.stdout.splitlines()[0], "NO_KEY", r.stdout)
        self.assertIn("這是私鑰", r.stdout)
        self.assertNotIn(E2E_PRIV[8:], r.stdout)
        self.assertEqual(Collector.raw, [])

    @unittest.skipIf(os.name == "nt", "Windows 沒有 Unix 權限")
    def test_setup_file_is_private(self):
        base = self.url[: -len("/ingest")]
        r = self.open_(("--setup", "--url", base), {"OFFICE_SETUP_INGEST": INGEST})
        self.assertEqual(r.stdout.splitlines()[0], "OK", r.stdout + r.stderr)
        self.assertEqual(self.cfg.stat().st_mode & 0o777, 0o600, "新建的設定檔要是 0600")
        # 已經存在、權限太寬的檔案，寫完也要變成 0600，而且原本的其他設定保留
        self.cfg.write_text(json.dumps({"other": {"x": 1}}))
        os.chmod(self.cfg, 0o644)
        r = self.open_(("--setup", "--url", base), {"OFFICE_SETUP_INGEST": INGEST})
        self.assertEqual(r.stdout.splitlines()[0], "OK", r.stdout + r.stderr)
        self.assertEqual(self.cfg.stat().st_mode & 0o777, 0o600, "已存在的設定檔也要改成 0600")
        saved = json.loads(self.cfg.read_text(encoding="utf-8"))
        self.assertEqual((saved["other"], saved["monitor"]["ingest_token"]), ({"x": 1}, INGEST))
        src = (HOOKS / "office_open.py").read_text(encoding="utf-8")
        self.assertIn("os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600", src)

    def test_key_help_says_where_not_to_put_key(self):
        sys.path.insert(0, str(HOOKS))
        import office_open
        h = office_open.key_help()
        for words in ("--gen-keys", "OFFICE_E2E_PUBKEY", "e2e_pubkey", "密碼管理器",
                      "絕不放進雲端環境、GitHub、Cloudflare、設定檔或任何專案檔案", "Claude 不要代跑"):
            self.assertIn(words, h)
        self.assertNotIn("OFFICE_E2E_KEY", h)
        self.assertNotIn("token_hex", h)

    def test_gen_keys_prints_two_keys_and_writes_nothing(self):
        def snapshot(*dirs):
            out = {}
            for d in dirs:
                for p in pathlib.Path(d).rglob("*"):
                    out[str(p)] = p.stat().st_mtime_ns if p.is_file() else None
            return out
        for hooks in (HOOKS, PLUGIN_HOOKS):
            with tempfile.TemporaryDirectory() as home, tempfile.TemporaryDirectory() as cwd, \
                    tempfile.TemporaryDirectory() as tmp:
                (pathlib.Path(home) / ".claude").mkdir()
                env = dict(CLEAN_ENV, HOME=home, USERPROFILE=home, TMPDIR=tmp, TEMP=tmp, TMP=tmp, OFFICE_CONFIG="")
                env.pop("PYTHONDONTWRITEBYTECODE", None)
                before = snapshot(home, cwd, tmp, hooks)
                r = subprocess.run([sys.executable, str(hooks / "office_open.py"), "--gen-keys"], capture_output=True,
                                   text=True, env=env, cwd=cwd, timeout=60)
                after = snapshot(home, cwd, tmp, hooks)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(before, after, "--gen-keys 不能寫任何檔案（HOME、目前資料夾、暫存資料夾、hooks 資料夾）")
            lines = r.stdout.splitlines()
            self.assertEqual(lines[0], "KEYS")
            pubs = [l for l in lines if l.startswith("AIO-PK1-")]
            privs = [l for l in lines if l.startswith("AIO-SK1-")]
            self.assertEqual((len(pubs), len(privs)), (1, 1), r.stdout.replace(privs[0] if privs else "\0", "<私鑰>"))
            d, pub = oc.parse_e2e_privkey(privs[0])
            self.assertEqual(oc.parse_e2e_pubkey(pubs[0]), pub)
            self.assertIn(oc.e2e_fingerprint(pub), r.stdout)
            sid = oc.e2e_sid_hash(pub, "x")
            self.assertEqual(oc.e2e_decrypt(d, pub, sid, 9, oc.e2e_encrypt(pub, sid, 9, b"ok")), b"ok")
            # 每把鑰匙的上一行說明它該放哪裡
            self.assertIn("OFFICE_E2E_PUBKEY", lines[lines.index(pubs[0]) - 1])
            self.assertIn("monitor.e2e_pubkey", lines[lines.index(pubs[0]) - 1])
            self.assertIn("密碼管理器", lines[lines.index(privs[0]) - 1])
            self.assertIn("絕不放進雲端環境、repo 或任何檔案", lines[lines.index(privs[0]) - 1])
        # 兩次產生的鑰匙不一樣
        r2 = subprocess.run([sys.executable, str(HOOKS / "office_open.py"), "--gen-keys"], capture_output=True, text=True,
                            env=dict(CLEAN_ENV), timeout=60)
        self.assertNotIn(privs[0], r2.stdout)

    def test_gen_keys_without_cryptography(self):
        with tempfile.TemporaryDirectory() as d:
            r = run(HOOKS / "office_open.py", None, ("--gen-keys",), no_crypto_env(d))
        self.assertEqual(r.stdout.splitlines()[0], "NO_CRYPTO")
        self.assertNotIn("AIO-", r.stdout)

    def test_unreachable(self):
        self.cfg.parent.mkdir(parents=True)
        self.cfg.write_text(json.dumps({"monitor": {"ingest_url": "http://127.0.0.1:9/ingest", "ingest_token": "x"}}))
        r = self.open_()
        self.assertEqual(r.stdout.splitlines()[0], "UNREACHABLE")

    def test_cloud_env_vars_alone_are_enough(self):
        # 雲端環境沒有 ~/.claude/ai-office.json，只有 OFFICE_INGEST_URL / OFFICE_INGEST_TOKEN
        r = self.open_(env={"OFFICE_INGEST_URL": self.url, "OFFICE_INGEST_TOKEN": INGEST})
        self.assertEqual(r.stdout.splitlines()[0], "OK", r.stdout + r.stderr)

    def _picky(self):
        srv = http.server.HTTPServer(("127.0.0.1", 0), PickyCloudflare)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.shutdown)
        return f"http://127.0.0.1:{srv.server_port}"

    def test_not_blocked_like_python_default_user_agent(self):
        # 以前用 urllib 預設 User-Agent，Cloudflare 回 403，被誤判成網路沒放行
        base = self._picky()
        for path in (os.environ.get("PATH", ""), "/nonexistent"):  # 有 curl 和沒有 curl 兩種
            r = self.open_(env={"OFFICE_INGEST_URL": base + "/ingest", "OFFICE_INGEST_TOKEN": INGEST, "PATH": path})
            self.assertEqual(r.stdout.splitlines()[0], "OK", r.stdout + r.stderr)

    def test_proxy_block_is_explained(self):
        base = self._picky()
        r = self.open_(env={"OFFICE_INGEST_URL": base + "/proxy/ingest", "OFFICE_INGEST_TOKEN": INGEST})
        lines = r.stdout.splitlines()
        self.assertEqual(lines[0], "UNREACHABLE")
        self.assertIn("網路設定", lines[1])

    def test_setup_needs_token_from_env(self):
        r = self.open_(("--setup", "--url", "https://example.workers.dev"))
        self.assertEqual(r.stdout.splitlines()[0], "SETUP_ERROR")
        self.assertFalse(self.cfg.exists())

    # 繼承來的 OfficeHook 測試不用在這裡重跑
    test_sends_event_with_token = test_nothing_sent_without_url = test_secrets_are_masked = None
    test_sensitive_file_content_is_dropped = test_plugin_prefix_is_stripped = test_huge_event_is_trimmed = None
    test_thinking_summaries_are_read_from_transcript = test_personal_config_file_is_read = None
    test_personal_config_in_home_folder = test_event_says_where_it_came_from = None
    test_sends_only_ciphertext = test_nothing_sent_without_key = None
    test_lone_surrogate_event_is_sent = test_debug_log_has_no_content = test_debug_calls_never_format_content = None


# ---------------------------------------------------------------- 端對端加密

HAS_CRYPTOGRAPHY = oc._cryptography_ok()


def no_crypto_env(d):
    """在暫存資料夾放一個會 ImportError 的假 cryptography 套件，讓子程序以為沒裝 cryptography。"""
    pkg = pathlib.Path(d) / "cryptography"
    pkg.mkdir()
    (pkg / "__init__.py").write_text('raise ImportError("blocked by test")\n')
    return {"PYTHONPATH": str(d)}


class E2E(unittest.TestCase):
    """office_config 的端對端加密（v2 兩把鑰匙）：hook 端只有公鑰、自己解不開；鑰匙錯、AAD 或密文被改都解不開；
    沒公鑰或沒工具就完全不送。"""

    def test_cryptography_available(self):
        self.assertTrue(HAS_CRYPTOGRAPHY, "這台電腦沒有 cryptography 套件：python3 -m pip install --user cryptography")
        self.assertEqual(oc.e2e_backend(), "cryptography")

    def test_backend_needs_x25519_hkdf_and_aesgcm(self):
        # 三個任何一個 import 不到，就當作沒有加密工具（完全不送）
        for mod in ("cryptography.hazmat.primitives.asymmetric.x25519", "cryptography.hazmat.primitives.kdf.hkdf",
                    "cryptography.hazmat.primitives.ciphers.aead"):
            with mock.patch.dict(sys.modules, {mod: None}):
                self.assertIsNone(oc.e2e_backend(), mod)
                self.assertIsNone(oc.e2e_encrypt(E2E_PUBRAW, "0" * 32, 1, b"x"), mod)
                self.assertEqual(oc.encrypt_events(self.cfg(), [{"hook_event_name": "Stop", "session_id": "s"}]), [], mod)

    def test_openssl_backend_is_gone(self):
        # 使用者決定拿掉 openssl 備援：程式碼裡不能再有 openssl 後端（專案和外掛兩份都查）
        for name in ("_openssl_bin", "_aes_ecb_openssl", "_openssl_ok", "_ghash", "_gcm_openssl", "_BACKENDS"):
            self.assertFalse(hasattr(oc, name), name)
        for hooks in (HOOKS, PLUGIN_HOOKS):
            src = (hooks / "office_config.py").read_text(encoding="utf-8")
            code = "\n".join(l for l in src.splitlines() if not l.lstrip().startswith("#"))
            self.assertNotIn("openssl", code.lower(), hooks)
            self.assertNotIn("openssl", (hooks / "office_open.py").read_text(encoding="utf-8").lower())

    def test_load_roster_is_gone(self):
        self.assertFalse(hasattr(oc, "load_roster"), "dispatch_guard 移除後沒有人用 load_roster")

    def test_old_symmetric_key_code_is_gone(self):
        # 不相容舊格式：舊的對稱金鑰介面和名稱全部刪掉（專案和外掛的 hooks 都查）
        for name in ("parse_e2e_key", "e2e_key", "_derive", "_gcm", "_HEX64", "_B64"):
            self.assertFalse(hasattr(oc, name), name)
        self.assertEqual((oc.E2E_ENV, oc.E2E_VERSION, oc.E2E_MIN_RAW), ("OFFICE_E2E_PUBKEY", 2, 61))
        for hooks in (HOOKS, PLUGIN_HOOKS):
            for f in hooks.glob("*.py"):
                src = f.read_text(encoding="utf-8")
                for old in ("OFFICE_E2E_KEY", "e2e_key", "e2e v1", "aio1|", "token_hex"):
                    self.assertNotIn(old, src, f"{f}: {old}")

    def test_interop_interface_exists(self):
        # office/test/interop_gen.py（前端組）直接呼叫這些名稱
        for name in ("parse_e2e_pubkey", "parse_e2e_privkey", "format_e2e_pubkey", "format_e2e_privkey", "e2e_pubkey",
                     "e2e_fingerprint", "e2e_sid_hash", "e2e_encrypt", "e2e_decrypt", "e2e_generate_keypair",
                     "e2e_backend"):
            self.assertTrue(callable(getattr(oc, name, None)), name)

    def test_key_formats(self):
        import base64
        self.assertEqual(len(E2E_PUB), 8 + 43)
        self.assertEqual(len(E2E_PRIV), 8 + 86)
        self.assertEqual(oc.format_e2e_pubkey(E2E_PUBRAW), E2E_PUB)
        self.assertEqual(oc.format_e2e_privkey(E2E_D, E2E_PUBRAW), E2E_PRIV)
        # 前後的 ASCII 空白（空格、\t \n \r \v \f）會去掉
        for ws in (" ", "\t", "\n", "\r", "\x0b", "\x0c", " \t\r\n"):
            self.assertEqual(oc.parse_e2e_pubkey(ws + E2E_PUB + ws), E2E_PUBRAW, repr(ws))
            self.assertEqual(oc.parse_e2e_privkey(ws + E2E_PRIV + ws), (E2E_D, E2E_PUBRAW), repr(ws))
        # 其他空白（不換行空格、全形空格、零寬…）不去，整把視為無效
        for ws in (" ", "　", "﻿", "​", " ", "\x85"):
            for wrap in (ws + E2E_PUB, E2E_PUB + ws, ws + E2E_PUB + ws):
                self.assertIsNone(oc.parse_e2e_pubkey(wrap), repr(ws))
            self.assertIsNone(oc.parse_e2e_privkey(ws + E2E_PRIV + ws), repr(ws))
        body = E2E_PUB[8:]
        # 最後一個字元的低 4 位元不算進 32 bytes：換掉它解出來一樣，但不是正規編碼，要拒絕
        last = "AEIMQUYcgkosw048"
        alt = [c for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
               if c != body[-1] and base64.urlsafe_b64decode(body[:-1] + c + "=") == E2E_PUBRAW]
        self.assertTrue(alt)
        self.assertIn(body[-1], last)
        bad_pubs = ["", None, 123, "AIO-PK1-", "aio-pk1-" + body, "AIO-PK2-" + body, "AIO-SK1-" + body,
                    "AIO-PK1-" + body[:-1], "AIO-PK1-" + body + "A", "AIO-PK1-" + body + "=",
                    "AIO-PK1-" + body[:-1] + "+", "AIO-PK1-" + body[:-1] + alt[0], "AIO-PK1- " + body,
                    oc._b64url(E2E_PUBRAW), E2E_PUBRAW.hex(), E2E_PRIV]
        for bad in bad_pubs:
            self.assertIsNone(oc.parse_e2e_pubkey(bad), repr(bad))
        other_d, other_pub = oc.parse_e2e_privkey(oc.e2e_generate_keypair()[0])
        bad_privs = ["", None, E2E_PUB, "aio-sk1-" + E2E_PRIV[8:], E2E_PRIV[:-1], E2E_PRIV + "A",
                     oc.format_e2e_privkey(E2E_D, other_pub),   # 公鑰跟私鑰不是一對
                     oc.format_e2e_privkey(other_d, E2E_PUBRAW)]
        for bad in bad_privs:
            self.assertIsNone(oc.parse_e2e_privkey(bad), repr(bad)[:30])

    def test_key_sources_in_order(self):
        env_priv, env_pub = oc.e2e_generate_keypair()
        cfg = {"monitor": {"e2e_pubkey": E2E_PUB}}
        with mock.patch.dict(os.environ, {"OFFICE_E2E_PUBKEY": env_pub}):
            self.assertEqual(oc.e2e_pubkey(cfg), oc.parse_e2e_pubkey(env_pub))
            self.assertFalse(oc.e2e_privkey_misplaced(cfg))
        for broken in ("not-a-key", "", env_priv):
            with mock.patch.dict(os.environ, {"OFFICE_E2E_PUBKEY": broken}):
                self.assertEqual(oc.e2e_pubkey(cfg), E2E_PUBRAW, broken[:10])
                self.assertIsNone(oc.e2e_pubkey({"monitor": {}}))
        with mock.patch.dict(os.environ, {"OFFICE_E2E_PUBKEY": env_priv}):
            self.assertTrue(oc.e2e_privkey_misplaced({}))
        with mock.patch.dict(os.environ, {"OFFICE_E2E_PUBKEY": ""}):
            self.assertIsNone(oc.e2e_pubkey({"monitor": {"e2e_pubkey": E2E_PRIV}}))
            self.assertTrue(oc.e2e_privkey_misplaced({"monitor": {"e2e_pubkey": E2E_PRIV}}))
            # 舊的欄位名稱不再讀
            self.assertIsNone(oc.e2e_pubkey({"monitor": {"e2e_key": E2E_PUB}}))

    def test_template_has_no_key_field(self):
        tpl = (ROOT / "config" / "office.example.json").read_text(encoding="utf-8")
        for words in ("e2e_key", "AIO-SK1-"):
            self.assertNotIn(words, tpl)

    def test_fingerprint_and_sid_hash_match_spec(self):
        import hashlib
        import hmac as hm
        self.assertEqual(oc.e2e_fingerprint(E2E_PUBRAW), hashlib.sha256(E2E_PUBRAW).hexdigest()[:8])
        self.assertRegex(oc.e2e_fingerprint(E2E_PUBRAW), r"^[0-9a-f]{8}$")
        sid_key = hm.new(E2E_PUBRAW, b"ai-office e2e v2 sid", hashlib.sha256).digest()
        want = hm.new(sid_key, "會話-1".encode(), hashlib.sha256).hexdigest()[:32]
        self.assertEqual(oc.e2e_sid_hash(E2E_PUBRAW, "會話-1"), want)
        self.assertRegex(want, WIRE_SID)

    def test_blob_layout_matches_spec(self):
        # 用 cryptography 照規格獨立算一次，跟 e2e_encrypt 的結果逐 byte 比對
        import base64
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        from cryptography.hazmat.primitives.kdf.hkdf import HKDF
        eph, nonce = os.urandom(32), os.urandom(12)
        sid = oc.e2e_sid_hash(E2E_PUBRAW, "abc")
        blob = oc.e2e_encrypt(E2E_PUBRAW, sid, 1234567890123, "你好".encode(), _eph=eph, _nonce=nonce)
        self.assertNotIn("=", blob)
        raw = base64.urlsafe_b64decode(blob + "=" * (-len(blob) % 4))
        e_sk = X25519PrivateKey.from_private_bytes(eph)
        e_pk = e_sk.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        self.assertEqual((raw[0], raw[1:33], raw[33:45]), (2, e_pk, nonce))
        self.assertEqual(len(raw), 61 + len("你好".encode()))
        shared = e_sk.exchange(X25519PublicKey.from_public_bytes(E2E_PUBRAW))
        key = HKDF(algorithm=hashes.SHA256(), length=32, salt=e_pk + E2E_PUBRAW, info=b"ai-office e2e v2").derive(shared)
        aad = f"aio2|{sid}|1234567890123".encode()
        self.assertEqual(AESGCM(key).encrypt(nonce, "你好".encode(), aad), raw[45:])
        self.assertEqual(oc.e2e_decrypt(E2E_D, E2E_PUBRAW, sid, 1234567890123, blob), "你好".encode())
        # 沒指定 _eph 時每筆都是新的臨時金鑰
        a = oc._unb64url(oc.e2e_encrypt(E2E_PUBRAW, sid, 1, b"x"))
        b = oc._unb64url(oc.e2e_encrypt(E2E_PUBRAW, sid, 1, b"x"))
        self.assertNotEqual(a[1:33], b[1:33])

    def test_roundtrip_sizes(self):
        for n in (0, 1, 15, 16, 17, 1000, oc.E2E_MAX_PLAINTEXT):
            pt = os.urandom(n)
            sid = oc.e2e_sid_hash(E2E_PUBRAW, f"s{n}")
            blob = oc.e2e_encrypt(E2E_PUBRAW, sid, 42, pt)
            self.assertEqual(oc.e2e_decrypt(E2E_D, E2E_PUBRAW, sid, 42, blob), pt)
        self.assertEqual(len(blob), oc.E2E_MAX_BLOB, "明文上限加密後剛好等於 blob 上限")
        self.assertEqual(oc.E2E_MAX_PLAINTEXT, 24539)

    def test_hook_side_cannot_decrypt_its_own_output(self):
        # (a) hook 端（和同一環境裡的 agent）知道的一切：公鑰、ingest token、sid、ts、設定裡的其他值、
        #     這些值的雜湊和衍生值……拿來當私鑰都解不開自己送出的資料
        import hashlib
        import hmac as hm
        cfg = dict(self.cfg(), cloudflare={"api_token": "cf-" + "token-abcdef123456"})
        cfg["monitor"]["view_token"] = "view-" + "pass-123456"
        evs = oc.encrypt_events(cfg, [{"hook_event_name": "Stop", "session_id": "sess-1", "ts": 77}])
        self.assertEqual(len(evs), 1)
        w = evs[0]
        raw = oc._unb64url(w["blob"])
        known = [E2E_PUBRAW, E2E_PUB.encode(), INGEST.encode(), w["sid"].encode(), str(w["ts"]).encode(),
                 b"sess-1", cfg["cloudflare"]["api_token"].encode(), cfg["monitor"]["view_token"].encode(),
                 cfg["monitor"]["ingest_url"].encode(), raw[1:33], raw[33:45], bytes(32), b"\xff" * 32]
        cands = set()
        for v in known:
            cands.add(hashlib.sha256(v).digest())
            cands.add(hm.new(E2E_PUBRAW, v, hashlib.sha256).digest())
            cands.add((v + bytes(32))[:32])
            cands.add(hm.new(v, b"ai-office e2e v2", hashlib.sha256).digest())
        cands.add(hm.new(E2E_PUBRAW, b"ai-office e2e v2 sid", hashlib.sha256).digest())
        self.assertNotIn(E2E_D, cands)
        for d in cands:
            for pub in (E2E_PUBRAW, raw[1:33]):
                self.assertIsNone(oc.e2e_decrypt(d, pub, w["sid"], w["ts"], w["blob"]))
        # 公鑰字串本身也不是私鑰
        self.assertIsNone(oc.parse_e2e_privkey(E2E_PUB))
        self.assertIsNone(oc.parse_e2e_privkey("AIO-SK1-" + E2E_PUB[8:] + E2E_PUB[8:]))
        # 只有真正的私鑰解得開
        self.assertIsNotNone(oc.e2e_decrypt(E2E_D, E2E_PUBRAW, w["sid"], w["ts"], w["blob"]))

    def test_wrong_private_key_fails(self):
        # (b) 別把私鑰解不開；私鑰對、但配錯公鑰（HKDF salt 不同）也解不開
        sid = oc.e2e_sid_hash(E2E_PUBRAW, "s1")
        blob = oc.e2e_encrypt(E2E_PUBRAW, sid, 1000, b"hello world")
        for _ in range(3):
            d, pub = oc.parse_e2e_privkey(oc.e2e_generate_keypair()[0])
            self.assertIsNone(oc.e2e_decrypt(d, pub, sid, 1000, blob))
            self.assertIsNone(oc.e2e_decrypt(d, E2E_PUBRAW, sid, 1000, blob))
            self.assertIsNone(oc.e2e_decrypt(E2E_D, pub, sid, 1000, blob))
        self.assertIsNone(oc.e2e_decrypt(os.urandom(32), E2E_PUBRAW, sid, 1000, blob))

    def test_tampering_fails(self):
        # (c) AAD（sid、ts）、版本 byte、臨時公鑰、nonce、密文、tag 任何一處被改都解不開
        sid = oc.e2e_sid_hash(E2E_PUBRAW, "s1")
        blob = oc.e2e_encrypt(E2E_PUBRAW, sid, 1000, b"hello world")
        dec = lambda s_, t_, b_: oc.e2e_decrypt(E2E_D, E2E_PUBRAW, s_, t_, b_)  # noqa: E731
        self.assertEqual(dec(sid, 1000, blob), b"hello world")
        self.assertIsNone(dec(oc.e2e_sid_hash(E2E_PUBRAW, "s2"), 1000, blob), "sid 換掉")
        self.assertIsNone(dec(sid[:-1] + ("0" if sid[-1] != "0" else "1"), 1000, blob), "sid 改一個字")
        self.assertIsNone(dec(sid, 1001, blob), "ts 改掉")
        self.assertIsNone(dec(sid, 999, blob), "ts 改掉")
        raw = bytearray(oc._unb64url(blob))
        for v in (0x00, 0x01, 0x03, 0x82, 0xFF):
            self.assertIsNone(dec(sid, 1000, oc._b64url(bytes([v]) + bytes(raw[1:]))), f"版本 byte {v:#x}")
        for pos, what in ((1, "臨時公鑰第 1 byte"), (16, "臨時公鑰中間"), (32, "臨時公鑰最後"), (33, "nonce"),
                          (45, "密文"), (len(raw) - 1, "tag")):
            t = bytearray(raw)
            t[pos] ^= 1
            self.assertIsNone(dec(sid, 1000, oc._b64url(bytes(t))), what)
        other_epk = oc._unb64url(oc.e2e_encrypt(E2E_PUBRAW, sid, 1000, b"hello world"))[1:33]
        self.assertIsNone(dec(sid, 1000, oc._b64url(bytes(raw[:1]) + other_epk + bytes(raw[33:]))), "換成別筆的臨時公鑰")
        self.assertIsNone(dec(sid, 1000, oc._b64url(bytes(raw[:60]))), "比 61 bytes 短")
        self.assertIsNone(dec(sid, 1000, "not base64!"))
        self.assertIsNone(dec(sid, 1000, blob + "="))

    def test_self_test_needs_only_the_public_key(self):
        self.assertTrue(oc.e2e_self_test(E2E_PUBRAW))
        with mock.patch.object(oc, "_cryptography_ok", return_value=False):
            self.assertFalse(oc.e2e_self_test(E2E_PUBRAW))

    def cfg(self, url="http://127.0.0.1:9/ingest"):
        return {"monitor": {"ingest_url": url, "ingest_token": INGEST, "e2e_pubkey": E2E_PUB}}

    def test_curl_stdin_has_no_plaintext(self):
        # (d) 攔下 post_events 交給 curl 的 stdin：沒有任何明文片段、沒有鑰匙，只有 {ts, sid, blob}；token 只在標頭
        marker = "plain-marker-" + uuid.uuid4().hex
        evs = [{"hook_event_name": "UserPromptSubmit", "session_id": "sess-" + marker, "ts": 5,
                "prompt": "機密內容 " + marker, "cwd": "/home/x/" + marker},
               {"hook_event_name": "PreToolUse", "session_id": "sess-" + marker, "ts": 6, "tool_name": "Bash",
                "tool_input": {"command": "cat /etc/" + marker}}]
        for wait in (True, False):
            with mock.patch.object(oc.subprocess, "run") as run_, mock.patch.object(oc.subprocess, "Popen") as popen:
                oc.post_events(self.cfg(), evs, wait=wait)
            if wait:
                args, data = run_.call_args.args[0], run_.call_args.kwargs["input"]
            else:
                args = popen.call_args.args[0]
                data = b"".join(c.args[0] for c in popen.return_value.stdin.write.call_args_list)
            self.assertIn("--data-binary", args)
            self.assertEqual(args[args.index("--data-binary") + 1], "@-", "內容只走 stdin，不放在參數裡")
            self.assertNotIn(marker, " ".join(args))
            text = data.decode("utf-8")
            for i in range(0, len(marker) - 5):
                self.assertNotIn(marker[i:i + 6], text)
            for words in ("機密", "UserPromptSubmit", "hook_event_name", "session_id", "prompt", "Bash", E2E_PUB,
                          E2E_PUB[8:], INGEST):
                self.assertNotIn(words, text)
            body = json.loads(text)
            self.assertEqual(len(body["events"]), 2)
            for w in body["events"]:
                self.assertEqual(set(w), {"ts", "sid", "blob"})
            opened = open_wire(body)["events"]
            self.assertEqual(opened[0]["prompt"], "機密內容 " + marker)

    def test_no_backend_sends_nothing(self):
        with mock.patch.object(oc, "_cryptography_ok", return_value=False), \
             mock.patch.object(oc.subprocess, "run") as run_, mock.patch.object(oc.subprocess, "Popen") as popen:
            self.assertIsNone(oc.e2e_backend())
            self.assertIsNone(oc.e2e_encrypt(E2E_PUBRAW, "0" * 32, 1, b"x"))
            oc.post_events(self.cfg(), [{"hook_event_name": "Stop", "session_id": "s", "ts": 1}])
            oc.post_events(self.cfg(), [{"hook_event_name": "Stop", "session_id": "s", "ts": 1}], wait=False)
            run_.assert_not_called()
            popen.assert_not_called()

    def test_no_key_sends_nothing(self):
        for value in (None, E2E_PRIV, " " + E2E_PUB):
            cfg = self.cfg()
            if value is None:
                del cfg["monitor"]["e2e_pubkey"]
            else:
                cfg["monitor"]["e2e_pubkey"] = value
            with mock.patch.dict(os.environ, {"OFFICE_E2E_PUBKEY": ""}), \
                 mock.patch.object(oc.subprocess, "run") as run_, mock.patch.object(oc.subprocess, "Popen") as popen:
                oc.post_events(cfg, [{"hook_event_name": "Stop", "session_id": "s", "ts": 1}])
                run_.assert_not_called()
                popen.assert_not_called()

    def test_notices(self):
        cfg = self.cfg()
        with mock.patch.object(oc, "_cryptography_ok", return_value=False):
            msg = oc.e2e_notice(cfg)
        self.assertIn("python3 -m pip install --user cryptography", msg)
        self.assertNotIn("openssl", msg)
        self.assertIsNone(oc.e2e_notice(cfg))
        del cfg["monitor"]["e2e_pubkey"]
        msg = oc.e2e_notice(cfg)
        self.assertIn("OFFICE_E2E_PUBKEY", msg)
        self.assertIn("--gen-keys", msg)
        cfg["monitor"]["e2e_pubkey"] = E2E_PRIV
        msg = oc.e2e_notice(cfg)
        self.assertIn("這是私鑰", msg)
        self.assertIn("不會送出", msg)
        self.assertNotIn(E2E_PRIV[8:], msg)
        # 環境變數有正確公鑰、設定檔卻躺著私鑰：照送，但還是要提醒
        with mock.patch.dict(os.environ, {"OFFICE_E2E_PUBKEY": E2E_PUB}):
            msg = oc.e2e_notice(cfg)
        self.assertIn("這是私鑰", msg)
        self.assertNotIn("不會送出", msg)

    def test_no_crypto_in_hooks_and_open(self):
        # 子程序真的沒有 cryptography 時：office_hook 完全不送、office_notice 和 office_open 提示安裝指令
        with tempfile.TemporaryDirectory() as d:
            env = no_crypto_env(d)
            probe = subprocess.run([sys.executable, "-c", "import cryptography"], env=dict(CLEAN_ENV, **env),
                                   capture_output=True)
            self.assertNotEqual(probe.returncode, 0, "假的 cryptography 沒擋住")
            srv = http.server.HTTPServer(("127.0.0.1", 0), Collector)
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            self.addCleanup(srv.server_close)
            self.addCleanup(srv.shutdown)
            url = f"http://127.0.0.1:{srv.server_port}/ingest"
            Collector.reset()
            base = dict(env, OFFICE_INGEST_URL=url, OFFICE_INGEST_TOKEN=INGEST, **E2E_ENV)
            for hooks, args in ((HOOKS, ()), (PLUGIN_HOOKS, ("--plugin",))):
                r = run(hooks / "office_hook.py", {"hook_event_name": "Stop", "session_id": "s"}, args, base)
                self.assertEqual((r.returncode, r.stdout), (0, ""))
                n = run(hooks / "office_notice.py", {"hook_event_name": "SessionStart", "source": "startup"}, args, base)
                self.assertIn("python3 -m pip install --user cryptography", json.loads(n.stdout)["systemMessage"])
                o = run(hooks / "office_open.py", None, ("--no-open",), dict(base, OFFICE_CONFIG=os.devnull))
                self.assertEqual(o.stdout.splitlines()[0], "NO_CRYPTO", o.stdout + o.stderr)
                self.assertIn("python3 -m pip install --user cryptography", o.stdout)
            self.assertEqual(Collector.raw, [], "沒有 cryptography 時一個 byte 都不能送")

    def test_huge_event_fits_blob_limit(self):
        evs = oc.encrypt_events(self.cfg(), [{"hook_event_name": "PostToolUse", "session_id": "s", "ts": 5,
                                              "tool_response": "字" * 300000, "tool_input": {"x": ["y" * 90000] * 30}}])
        self.assertEqual(len(evs), 1)
        self.assertLessEqual(len(evs[0]["blob"]), oc.E2E_MAX_BLOB)
        ev = open_wire({"events": evs})["events"][0]
        self.assertEqual(ev["hook_event_name"], "PostToolUse")

    def test_wire_events_have_only_three_keys(self):
        evs = oc.encrypt_events(self.cfg(), [{"hook_event_name": "Stop", "session_id": "s"}, "垃圾",
                                             {"hook_event_name": "Thinking", "session_id": "s", "ts": "7", "text": "想"}])
        self.assertEqual(len(evs), 2)
        for w in evs:
            self.assertEqual(set(w), {"ts", "sid", "blob"})
        self.assertEqual(evs[1]["ts"], 7)
        self.assertGreater(evs[0]["ts"], 1_600_000_000_000)

    def test_keys_are_masked_inside_events(self):
        other_priv, other_pub = oc.e2e_generate_keypair()
        evs = oc.encrypt_events(self.cfg(), [{"hook_event_name": "PreToolUse", "session_id": "s", "ts": 1,
                                              "tool_input": {"command": f"echo {E2E_PUB} {other_priv} {other_pub}"}}])
        text = json.dumps(open_wire({"events": evs}), ensure_ascii=False)
        for k in (E2E_PUB, other_priv, other_pub, other_priv[8:], other_pub[8:]):
            self.assertNotIn(k, text)
        self.assertIn("私鑰已遮罩", text)
        self.assertIn(E2E_PUB, oc.known_secret_values(self.cfg()))

    def test_blob_limit_matches_worker(self):
        # Python 的 E2E_MAX_BLOB / E2E_MIN_RAW 和 Worker 必須一致，否則 hook 送的整包會被 400
        js = (ROOT / "office" / "src" / "limits.js").read_text(encoding="utf-8")
        m = re.search(r"MAX_BLOB_CHARS\s*=\s*([0-9_]+)", js)
        self.assertIsNotNone(m, "limits.js 找不到 MAX_BLOB_CHARS")
        self.assertEqual(int(m.group(1).replace("_", "")), oc.E2E_MAX_BLOB)
        self.assertEqual(oc.E2E_MAX_BLOB, 32800)
        self.assertEqual(oc.E2E_MAX_PLAINTEXT, 32800 * 3 // 4 - 61)
        worker = (ROOT / "office" / "src" / "index.js").read_text(encoding="utf-8")
        self.assertRegex(worker, r"const MIN_BLOB_BYTES = 61;")
        self.assertRegex(worker, r"const BLOB_VERSION = 0x02;")

    def test_largest_hook_event_is_not_cut_again(self):
        # office_hook 送出的事件最大 MAX_EVENT_BYTES（24000），之後再補 source/client/remote/ts；
        # 這樣的事件在 _plaintext 不能再被截斷，加密後也不能超過上限
        sys.path.insert(0, str(HOOKS))
        import office_hook
        ev = {"hook_event_name": "PostToolUse", "session_id": "s" * 36, "tool_response": ""}
        pad = office_hook.MAX_EVENT_BYTES - len(json.dumps(ev, ensure_ascii=False).encode())
        ev["tool_response"] = "字" * (pad // 3) + "x" * (pad % 3)
        self.assertEqual(len(json.dumps(ev, ensure_ascii=False).encode()), office_hook.MAX_EVENT_BYTES)
        ev.update(source="claude", client="claude-desktop-entrypoint-name", remote=True, ts=1765000000000)
        self.assertEqual(oc._plaintext(ev), json.dumps(ev, ensure_ascii=False).encode())
        thinking = {"hook_event_name": "Thinking", "session_id": "s" * 36, "agent_id": "a" * 40,
                    "text": office_hook.trim("思" * 9000, 4000), "ts": 1765000000000}
        self.assertEqual(oc._plaintext(thinking), json.dumps(thinking, ensure_ascii=False).encode())
        evs = oc.encrypt_events(self.cfg(), [ev, thinking])
        self.assertEqual(len(evs), 2)
        self.assertTrue(all(len(w["blob"]) <= oc.E2E_MAX_BLOB for w in evs))

    def test_lone_surrogate_is_still_sent(self):
        evs = oc.encrypt_events(self.cfg(), [{"hook_event_name": "UserPromptSubmit", "session_id": "s", "ts": 3,
                                              "prompt": "壞掉的 emoji \ud83d 後面還有字"}])
        self.assertEqual(len(evs), 1, "單獨的 surrogate 不能讓整筆被丟掉")
        self.assertEqual(open_wire({"events": evs})["events"][0]["prompt"], "壞掉的 emoji ? 後面還有字")


class SessionNotice(unittest.TestCase):
    """office_notice.py：有監控網址、沒有加密公鑰（或私鑰貼錯地方）時，對話開始提示一次（專案和外掛都有）。"""

    def notice(self, hooks, args, env, payload=None):
        r = run(hooks / "office_notice.py", payload or {"hook_event_name": "SessionStart", "source": "startup"}, args, env)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout) if r.stdout.strip() else None

    def test_notice(self):
        url = {"OFFICE_INGEST_URL": "https://example.invalid/ingest"}
        for hooks, args in ((HOOKS, ()), (PLUGIN_HOOKS, ("--plugin",))):
            out = self.notice(hooks, args, url)
            self.assertIn("OFFICE_E2E_PUBKEY", out["systemMessage"])
            self.assertIn("--gen-keys", out["systemMessage"])
            self.assertEqual(out["hookSpecificOutput"]["hookEventName"], "SessionStart")
            self.assertIsNone(self.notice(hooks, args, dict(url, **E2E_ENV)), "有公鑰就不提示")
            wrong = self.notice(hooks, args, dict(url, OFFICE_E2E_PUBKEY=E2E_PRIV))
            self.assertIn("這是私鑰", wrong["systemMessage"])
            self.assertNotIn(E2E_PRIV[8:], json.dumps(wrong))
            self.assertIsNone(self.notice(hooks, args, {}), "沒設網址就不提示")
            self.assertIsNone(self.notice(hooks, args, url, {"hook_event_name": "SessionStart", "source": "compact"}))

    def test_project_hook_wins_over_plugin(self):
        with tempfile.TemporaryDirectory() as proj:
            (pathlib.Path(proj) / ".claude" / "hooks").mkdir(parents=True)
            (pathlib.Path(proj) / ".claude" / "hooks" / "office_notice.py").write_text("")
            out = self.notice(PLUGIN_HOOKS, ("--plugin",), {"OFFICE_INGEST_URL": "https://example.invalid/ingest",
                                                            "CLAUDE_PROJECT_DIR": proj})
            self.assertIsNone(out, "專案自己有這支 hook 時，外掛那份不要重複提示")


# ---------------------------------------------------------------- 公開專案守門

def git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                   env=dict(CLEAN_ENV, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t",
                            GIT_COMMITTER_EMAIL="t@t", GIT_CONFIG_GLOBAL="/dev/null"))


class GuardPush(unittest.TestCase):
    """guard_push.py：在公開工具專案裡，推工作成果會被擋。"""

    def repo(self, origin):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        remote = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, remote)
        git(remote, "init", "-q", "--bare", "-b", "main")
        git(d, "init", "-q", "-b", "main")
        (pathlib.Path(d) / "README.md").write_text("x")
        git(d, "add", "-A")
        git(d, "commit", "-qm", "init")
        git(d, "remote", "add", "origin", remote)
        git(d, "push", "-q", "origin", "main")
        git(d, "fetch", "-q", "origin")
        git(d, "remote", "set-url", "origin", origin)
        git(d, "update-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
        return pathlib.Path(d)

    def push(self, d, cmd="git push origin main"):
        r = run(HOOKS / "guard_push.py", {"tool_name": "Bash", "cwd": str(d), "session_id": "s",
                                          "tool_input": {"command": cmd}})
        return json.loads(r.stdout)["hookSpecificOutput"]["permissionDecisionReason"] if r.stdout.strip() else None

    def commit(self, d, rel, text="x"):
        (d / rel).parent.mkdir(parents=True, exist_ok=True)
        (d / rel).write_text(text)
        git(d, "add", "-A")
        git(d, "commit", "-qm", rel)

    def test_work_output_blocked_in_tool_repo(self):
        d = self.repo("https://github.com/someone/ai-office.git")
        self.commit(d, "report/q3.md")
        self.assertIn("report/q3.md", self.push(d) or "")
        self.assertIsNotNone(self.push(d, "gh pr create --fill"))

    def test_tool_files_allowed_in_tool_repo(self):
        d = self.repo("git@github.com:someone/ai-office.git")
        self.commit(d, ".claude/agents/new-role.md")
        self.assertIsNone(self.push(d))

    def test_sensitive_file_blocked_even_in_tool_paths(self):
        d = self.repo("https://github.com/someone/ai-office")
        self.commit(d, "office/.dev.vars", "INGEST_TOKEN=abc")
        self.assertIn(".dev.vars", self.push(d) or "")

    def test_work_repo_is_not_guarded(self):
        d = self.repo("https://github.com/someone/ai-office-work.git")
        self.commit(d, "report/q3.md")
        self.assertIsNone(self.push(d))

    def test_non_push_commands_ignored(self):
        d = self.repo("https://github.com/someone/ai-office.git")
        self.commit(d, "report/q3.md")
        self.assertIsNone(self.push(d, "git status && git log"))


# ---------------------------------------------------------------- 金鑰和範圍檢查

class TemplateConfig(unittest.TestCase):
    """範本（config/office.example.json）裡的 monitor.ingest_url / e2e_pubkey 一律不採用；
    只認環境變數和個人設定檔。範本的其他設定照舊。專案和外掛兩份 office_config 都測。"""

    def modules(self):
        mods = [oc]
        spec = importlib.util.spec_from_file_location("office_config_plugin_copy", PLUGIN_HOOKS / "office_config.py")
        plugin_oc = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(plugin_oc)
        mods.append(plugin_oc)
        return mods

    def setup_root(self, office_json=None, user_json=None):
        d = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d, True)
        (d / "config").mkdir()
        (d / "config" / "office.example.json").write_text(json.dumps({
            "monitor": {"ingest_url": "https://template.example.invalid/ingest", "e2e_pubkey": E2E_PUB,
                        "send_thinking": False, "ingest_token": "", "view_token": ""},
            "guard": {"tool_repo": "from-template"},
        }), encoding="utf-8")
        if office_json is not None:
            (d / "config" / "office.json").write_text(json.dumps(office_json), encoding="utf-8")
        user = d / "user.json"
        if user_json is not None:
            user.write_text(json.dumps(user_json), encoding="utf-8")
        return d, user

    def load(self, mod, root, user, env=None):
        clean = {k: v for k, v in os.environ.items() if not k.startswith("OFFICE_")}
        clean.update({"OFFICE_CONFIG": str(user)}, **(env or {}))
        with mock.patch.object(mod, "ROOT", root), mock.patch.dict(os.environ, clean, clear=True):
            cfg = mod.load()
            return cfg, mod.e2e_pubkey(cfg)

    def test_template_monitor_values_are_ignored(self):
        root, user = self.setup_root()
        for mod in self.modules():
            cfg, pub = self.load(mod, root, user)
            self.assertNotIn("ingest_url", cfg.get("monitor", {}), mod.__file__)
            self.assertNotIn("e2e_pubkey", cfg.get("monitor", {}), mod.__file__)
            self.assertIsNone(pub, mod.__file__)
            # 範本的其他設定照舊
            self.assertIs(cfg["monitor"]["send_thinking"], False, mod.__file__)
            self.assertEqual(cfg["guard"]["tool_repo"], "from-template", mod.__file__)

    def test_personal_config_files_still_work(self):
        _, pub_other = oc.e2e_generate_keypair()
        root, user = self.setup_root(office_json={"monitor": {"ingest_url": "https://office-json.example.invalid/ingest"}},
                                     user_json={"monitor": {"e2e_pubkey": pub_other}})
        for mod in self.modules():
            cfg, pub = self.load(mod, root, user)
            self.assertEqual(cfg["monitor"]["ingest_url"], "https://office-json.example.invalid/ingest", mod.__file__)
            self.assertEqual(cfg["monitor"]["e2e_pubkey"], pub_other, mod.__file__)
            self.assertEqual(pub, oc.parse_e2e_pubkey(pub_other), mod.__file__)
        # 只有 ~/.claude/ai-office.json（OFFICE_CONFIG）有網址也採用
        root2, user2 = self.setup_root(user_json={"monitor": {"ingest_url": "https://user.example.invalid/ingest"}})
        for mod in self.modules():
            cfg, _ = self.load(mod, root2, user2)
            self.assertEqual(cfg["monitor"]["ingest_url"], "https://user.example.invalid/ingest", mod.__file__)

    def test_env_vars_still_work(self):
        root, user = self.setup_root()
        _, pub_env = oc.e2e_generate_keypair()
        for mod in self.modules():
            cfg, pub = self.load(mod, root, user, {"OFFICE_INGEST_URL": "https://env.example.invalid/ingest", "OFFICE_E2E_PUBKEY": pub_env})
            self.assertEqual(cfg["monitor"]["ingest_url"], "https://env.example.invalid/ingest", mod.__file__)
            self.assertEqual(pub, oc.parse_e2e_pubkey(pub_env), mod.__file__)


class Checks(unittest.TestCase):

    def files(self, names):
        f = tempfile.NamedTemporaryFile("w", delete=False, suffix=".txt")
        f.write("\n".join(names))
        f.close()
        self.addCleanup(os.unlink, f.name)
        return f.name

    def test_public_paths(self):
        ok = run(ROOT / "scripts" / "check_public_paths.py", args=[self.files([".claude/agents/cto.md", "plugins/ai-office/README.md", "README.en.md"])])
        bad = run(ROOT / "scripts" / "check_public_paths.py", args=[self.files(["CLAUDE.md", "docs/plan.md"])])
        self.assertEqual(ok.returncode, 0, ok.stdout)
        self.assertEqual(bad.returncode, 1)
        self.assertIn("docs/plan.md", bad.stdout)

    def test_secrets_found_without_printing_them(self):
        with tempfile.TemporaryDirectory() as d:
            p = pathlib.Path(d) / "leak.py"
            p.write_text(f'GITHUB = "{FAKE_KEY}"\n')
            r = run(ROOT / "scripts" / "check_secrets.py", args=[str(p)])
            self.assertEqual(r.returncode, 1)
            self.assertNotIn(FAKE_KEY, r.stdout)

    def test_whole_repo_has_no_secrets(self):
        tracked = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True).stdout.split()
        r = run(ROOT / "scripts" / "check_secrets.py", args=["--files-from", self.files(tracked)], cwd=ROOT)
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_e2e_keys_are_found(self):
        # (e) 私鑰格式一定要抓到（防 commit）；公鑰也抓，並標明「不算洩漏但不該進公開 repo」
        priv, pub = oc.e2e_generate_keypair()
        for fmt in ("{k}", '"{k}"', "OFFICE_E2E_PUBKEY={k}", 'export X="{k}"', '{{"monitor": {{"e2e_pubkey": "{k}"}}}}',
                    "key: {k}", "  my key is {k} ok", "`{k}`", "x={k};"):
            hits = oc.find_secrets("x = 1\n" + fmt.format(k=priv) + "\n")
            self.assertTrue(any("私鑰" in label and line == 2 for label, line in hits), (fmt, hits))
            hits = oc.find_secrets("x = 1\n" + fmt.format(k=pub) + "\n")
            self.assertTrue(any("公鑰" in label and "不算洩漏" in label and line == 2 for label, line in hits), (fmt, hits))
        not_found = {
            "公鑰說明文字": "OFFICE_E2E_PUBKEY=AIO-PK1-...", "私鑰佔位": "AIO-SK1-<86 個字元>",
            "太短的私鑰": "AIO-SK1-" + priv[8:60], "小寫前綴": "aio-sk1-" + priv[8:],
            "pip 雜湊": "pkg==1.0 --hash=sha256:" + "ab" * 32, "git commit": "commit " + "cd" * 32,
        }
        for label, text in not_found.items():
            self.assertEqual(oc.find_secrets(text), [], label)
        # 送出前的遮罩也會蓋掉兩把鑰匙
        masked = oc.mask_text(f"a {priv} b {pub} c")
        self.assertNotIn(priv[8:], masked)
        self.assertNotIn(pub[8:], masked)

    def test_old_e2e_key_rules_are_gone(self):
        # OFFICE_E2E_KEY / e2e_key 專用的規則已刪除；通用規則（名稱帶 token/secret… 的設定）照舊
        labels = [label for label, _ in oc.STRICT_PATTERNS]
        self.assertNotIn("端對端加密金鑰", labels)
        self.assertNotIn("64 位 hex 金鑰", labels)
        self.assertTrue(oc.find_secrets('API_TOKEN = "' + "Zx9" * 6 + '"'))
        self.assertTrue(oc.find_secrets("export MY_SECRET=" + "Zx9" * 6))

    def test_check_secrets_script_finds_e2e_keys(self):
        priv, pub = oc.e2e_generate_keypair()
        with tempfile.TemporaryDirectory() as d:
            files = {"a.txt": priv + "\n", "b.json": json.dumps({"note": priv}), "c.env.txt": f"OFFICE_E2E_PUBKEY={pub}\n",
                     "d.md": f"公鑰：{pub}\n"}
            for name, text in files.items():
                p = pathlib.Path(d) / name
                p.write_text(text)
                r = run(ROOT / "scripts" / "check_secrets.py", args=[str(p)])
                self.assertEqual(r.returncode, 1, name)
                self.assertNotIn(priv[8:], r.stdout)
                self.assertNotIn(pub[8:], r.stdout)
                self.assertIn("私鑰" if priv in text else "不算洩漏", r.stdout, name)
            r = run(ROOT / "scripts" / "check_secrets.py", args=[str(pathlib.Path(d) / "x" / "ai-office.json")])
            self.assertEqual(r.returncode, 1, "個人設定檔 ai-office.json 本身就不能上傳")

    def test_view_token_in_url_is_found(self):
        # 監控網址帶 VIEW_TOKEN（/?k=<hex>）一定要抓到；32 位以下 hex 不抓
        tok = "0123456789abcdef" * 3  # 48 位 hex，跟 office_open.py 產生的長度一樣
        for text in (f"https://office.example.workers.dev/?k={tok}", f"打開 https://x.dev/?a=1&k={tok} 看看",
                     f"/?k={tok[:32]}"):
            hits = oc.find_secrets("x\n" + text + "\n")
            self.assertTrue(any("觀看密碼" in label and line == 2 for label, line in hits), (text, hits))
        for text in (f"/?k={tok[:31]}", "/?k=<VIEW_TOKEN>", f"/?key={tok}", f"/?k={tok.upper()}", "/?k=${VIEW}"):
            self.assertFalse(any("觀看密碼" in label for label, _ in oc.find_secrets(text)), text)
        with tempfile.TemporaryDirectory() as d:
            p = pathlib.Path(d) / "notes.md"
            p.write_text(f"監控：https://office.example.workers.dev/?k={tok}\n")
            r = run(ROOT / "scripts" / "check_secrets.py", args=[str(p)])
            self.assertEqual(r.returncode, 1, r.stdout)
            self.assertIn("觀看密碼", r.stdout)
            self.assertNotIn(tok, r.stdout)

    def test_settings_local_is_ignored(self):
        r = subprocess.run(["git", "check-ignore", "-q", ".claude/settings.local.json"], cwd=ROOT)
        self.assertEqual(r.returncode, 0, ".claude/settings.local.json 要在 .gitignore 裡")

    def test_sensitive_names(self):
        sys.path.insert(0, str(HOOKS))
        import office_config as oc
        for name in (".env", "config/office.json", "office/.dev.vars", "id_rsa", "a/server.pem", ".env.local",
                     "~/.claude/ai-office.json", "C:\\Users\\me\\.claude\\ai-office.json"):
            self.assertTrue(oc.is_sensitive_path(name, allow_templates=True), name)
        for name in ("config/office.example.json", ".env.example", "id_rsa.pub", "README.md"):
            self.assertFalse(oc.is_sensitive_path(name, allow_templates=True), name)


# ---------------------------------------------------------------- 同步和發佈

class Sync(unittest.TestCase):
    """sync_tool.py：工作專案 → 公開專案只帶工具檔案；公開專案 → 工作專案不碰工作成果。"""

    def work_repo(self):
        d = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d)
        git(d, "init", "-q", "-b", "main")
        shutil.copy2(ROOT / ".gitignore", d / ".gitignore")
        for rel, text in {"config/office.example.json": (ROOT / "config/office.example.json").read_text(encoding="utf-8"),
                          ".claude/agents/cto.md": "新版技術長", "scripts/x.py": "print(1)",
                          "report/q3.md": "工作成果", "config/office.json": '{"secret": 1}',
                          "office/.dev.vars": "INGEST_TOKEN=abc"}.items():
            (d / rel).parent.mkdir(parents=True, exist_ok=True)
            (d / rel).write_text(text, encoding="utf-8")
        git(d, "add", "-A")
        git(d, "commit", "-qm", "work")
        return d

    def test_mirror_publishes_only_tracked_tool_files(self):
        work = self.work_repo()
        pub = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, pub)
        git(pub, "init", "-q", "-b", "dev")
        for rel in (".claude/agents/old-role.md", ".claude/agents/cto.md", "notes/keep.md"):
            (pub / rel).parent.mkdir(parents=True, exist_ok=True)
            (pub / rel).write_text("舊")
        git(pub, "add", "-A")
        git(pub, "commit", "-qm", "old")
        r = run(ROOT / "scripts" / "sync_tool.py", args=["--mirror", str(work), str(pub)])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((pub / ".claude/agents/cto.md").read_text(encoding="utf-8"), "新版技術長")
        self.assertFalse((pub / ".claude/agents/old-role.md").exists(), "來源沒有的工具檔案要刪掉")
        self.assertTrue((pub / "notes/keep.md").exists(), "不是工具檔案的不能動")
        for leaked in ("report/q3.md", "config/office.json", "office/.dev.vars"):
            self.assertFalse((pub / leaked).exists(), f"{leaked} 不能發佈出去")

    def test_pull_from_upstream_keeps_work(self):
        up = self.work_repo()
        here = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, here)
        for rel, text in {"README.md": "我的說明", "report/mine.md": "我的成果", "scripts/old.py": "舊腳本"}.items():
            (here / rel).parent.mkdir(parents=True, exist_ok=True)
            (here / rel).write_text(text, encoding="utf-8")
        r = run(ROOT / "scripts" / "sync_tool.py", args=[str(up), str(here)])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((here / ".claude/agents/cto.md").read_text(encoding="utf-8"), "新版技術長")
        self.assertEqual((here / "README.md").read_text(encoding="utf-8"), "我的說明")
        self.assertTrue((here / "report/mine.md").exists())
        self.assertFalse((here / "config/office.json").exists())


# ---------------------------------------------------------------- 外掛

class Plugin(unittest.TestCase):

    def test_plugin_folder_matches_sources(self):
        r = run(ROOT / "scripts" / "build_plugin.py", args=["--check"])
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_hook_scripts_exist(self):
        settings = json.loads((ROOT / ".claude" / "settings.json").read_text(encoding="utf-8"))
        plugin = json.loads((PLUGIN / "hooks" / "hooks.json").read_text(encoding="utf-8"))
        for cfg, base, var in ((settings, ROOT, "${CLAUDE_PROJECT_DIR}"), (plugin, PLUGIN, "${CLAUDE_PLUGIN_ROOT}")):
            for groups in cfg["hooks"].values():
                for g in groups:
                    for h in g["hooks"]:
                        path = re.search(r'"([^"]+\.py)"', h["command"]).group(1).replace(var, str(base))
                        self.assertTrue(pathlib.Path(path).is_file(), path)

    def test_nesting_depth_reaches_staff(self):
        # 老闆 → 主管 → 組長 → 員工：主對話底下要能開到第三層
        settings = json.loads((ROOT / ".claude" / "settings.json").read_text(encoding="utf-8"))
        depth = int(settings.get("env", {}).get("CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH", 0))
        def level(slug):
            return 0 if slug == "boss" else 1 + level(ROLES[slug]["parent"])
        self.assertGreaterEqual(depth, max(level(s) for s in ROLES))

    def test_plugin_and_project_watch_the_same_events(self):
        settings = json.loads((ROOT / ".claude" / "settings.json").read_text(encoding="utf-8"))
        plugin = json.loads((PLUGIN / "hooks" / "hooks.json").read_text(encoding="utf-8"))
        self.assertEqual(set(settings["hooks"]), set(plugin["hooks"]))

    def test_manifest_and_marketplace(self):
        manifest = json.loads((PLUGIN / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
        market = json.loads((ROOT / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))
        entry = market["plugins"][0]
        self.assertEqual(entry["name"], manifest["name"])
        self.assertTrue((ROOT / entry["source"] / ".claude-plugin" / "plugin.json").is_file())
        self.assertEqual(len(list((PLUGIN / "agents").glob("*.md"))), 44)
        self.assertTrue((PLUGIN / "skills" / "boss" / "SKILL.md").is_file())
        self.assertTrue((PLUGIN / "skills" / "start" / "SKILL.md").is_file())

    def test_plugin_hook_command_runs_in_a_shell(self):
        # 外掛的指令會先試 python3、沒有再用 python（Windows），用 shell 實際跑一次同步的提示 hook
        plugin = json.loads((PLUGIN / "hooks" / "hooks.json").read_text(encoding="utf-8"))
        h = plugin["hooks"]["SessionStart"][0]["hooks"][0]
        self.assertIn("office_notice.py", h["command"])
        self.assertFalse(h.get("async"), "提示要同步執行，使用者才看得到")
        r = subprocess.run(["bash", "-c", h["command"]], input=json.dumps({"hook_event_name": "SessionStart", "source": "startup"}),
                           capture_output=True, text=True, timeout=60,
                           env=dict(CLEAN_ENV, CLAUDE_PLUGIN_ROOT=str(PLUGIN), OFFICE_INGEST_URL="https://example.invalid/ingest"))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("systemMessage", r.stdout)

    def test_hooks_do_not_need_fcntl(self):
        # Windows 沒有 fcntl：hooks 不能在最上面直接 import 它
        for name in ("office_hook.py", "office_notice.py", "office_config.py", "office_open.py"):
            text = (PLUGIN_HOOKS / name).read_text(encoding="utf-8")
            self.assertNotRegex(text, r"(?m)^import fcntl", name)
            self.assertNotIn('"/tmp/', text, name)


if __name__ == "__main__":
    unittest.main()

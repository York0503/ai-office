#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""AI 辦公室流程測試：只用 Python 標準庫，不需要安裝任何東西。

  python3 scripts/test_office.py        全部跑
  python3 scripts/test_office.py -v     列出每一項

每一支 hook 和腳本都當成黑盒子跑：餵它 Claude Code 會給的 JSON，看它的輸出和副作用。
專案本身和外掛（plugins/ai-office）兩份 hooks 都測。
"""
import http.server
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


# ---------------------------------------------------------------- 派工守門

class DispatchGuard(unittest.TestCase):
    """dispatch_guard.py：階層檢查和每輪上限。專案和外掛兩份都跑。"""

    hooks = HOOKS
    args = ()

    def setUp(self):
        self.sid = f"test-{uuid.uuid4().hex}"

    def prompt(self, text="幫我做一個登入頁", agent=None, env=None):
        p = {"hook_event_name": "UserPromptSubmit", "session_id": self.sid, "prompt": text}
        if agent:
            p.update(agent_id="a1", agent_type=agent)
        return run(self.hooks / "dispatch_guard.py", p, self.args, env)

    def dispatch(self, target, caller=None, env=None):
        p = {"hook_event_name": "PreToolUse", "session_id": self.sid, "tool_name": "Agent",
             "tool_input": {"subagent_type": target, "description": "測試", "prompt": "測試"}}
        if caller:
            p.update(agent_id=f"id-{caller}", agent_type=caller)
        r = run(self.hooks / "dispatch_guard.py", p, self.args, env)
        self.assertEqual(r.returncode, 0, r.stderr)
        if not r.stdout.strip():
            return None
        out = json.loads(r.stdout)["hookSpecificOutput"]
        self.assertEqual(out["permissionDecision"], "deny")
        return out["permissionDecisionReason"]

    def assertAllowed(self, target, caller=None, **kw):
        self.assertIsNone(self.dispatch(target, caller, **kw), f"{caller or 'boss'} → {target} 應該放行")

    def assertBlocked(self, target, caller=None, **kw):
        reason = self.dispatch(target, caller, **kw)
        self.assertIsNotNone(reason, f"{caller or 'boss'} → {target} 應該擋下")
        return reason

    def test_every_allowed_edge_passes(self):
        self.prompt(env={"OFFICE_MAX_DISPATCH": "0"})
        for parent, kids in CHILDREN.items():
            for kid in kids:
                self.assertAllowed(kid, None if parent == "boss" else parent, env={"OFFICE_MAX_DISPATCH": "0"})

    def test_skipping_a_level_is_blocked(self):
        self.prompt()
        self.assertIn("要交給他的主管去派", self.assertBlocked("api-engineer"))
        self.assertIn("不歸你管", self.assertBlocked("api-engineer", "cto"))

    def test_cross_department_is_blocked(self):
        self.prompt()
        self.assertIn("不歸你管", self.assertBlocked("reviewer", "cto"))
        self.assertIn("不歸你管", self.assertBlocked("web-engineer", "backend-lead"))
        self.assertIn("不歸你管", self.assertBlocked("cto", "qa-manager"))

    def test_staff_cannot_dispatch(self):
        self.prompt()
        self.assertIn("沒有部屬", self.assertBlocked("reviewer", "api-engineer"))
        self.assertIn("沒有部屬", self.assertBlocked("cto", "project-manager"))

    def test_outside_agents_boss_only(self):
        self.prompt()
        self.assertAllowed("Explore")
        self.assertAllowed("general-purpose")
        self.assertIn("組織外", self.assertBlocked("Explore", "cto"))

    def test_plugin_prefix_is_understood(self):
        self.prompt()
        self.assertAllowed("ai-office:cto")
        self.assertAllowed("ai-office:backend-lead", "ai-office:cto")
        self.assertAllowed("ai-office:api-engineer", "ai-office:backend-lead")
        self.assertBlocked("ai-office:api-engineer", "ai-office:cto")
        self.assertBlocked("ai-office:api-engineer")

    def test_round_limit_and_reset(self):
        env = {"OFFICE_MAX_DISPATCH": "3"}
        self.prompt(env=env)
        for _ in range(3):
            self.assertAllowed("cto", env=env)
        self.assertIn("上限 3", self.assertBlocked("cto", env=env))
        # 部屬交回結果、背景通知、subagent 自己的訊息：都不算新的一輪
        self.prompt("<task-notification>done</task-notification>", env=env)
        self.prompt("[Subagent hand-back] 結果", env=env)
        self.prompt("繼續", agent="cto", env=env)
        self.assertBlocked("cto", env=env)
        # 使用者回覆了：新的一輪，計數歸零
        self.prompt("好，繼續", env=env)
        self.assertAllowed("cto", env=env)

    def test_subagent_dispatches_count_too(self):
        env = {"OFFICE_MAX_DISPATCH": "2"}
        self.prompt(env=env)
        self.assertAllowed("cto", env=env)
        self.assertAllowed("backend-lead", "cto", env=env)
        self.assertBlocked("api-engineer", "backend-lead", env=env)

    def test_blocked_dispatch_does_not_use_up_the_limit(self):
        env = {"OFFICE_MAX_DISPATCH": "1"}
        self.prompt(env=env)
        self.assertBlocked("api-engineer", env=env)
        self.assertAllowed("cto", env=env)

    def test_other_tools_are_ignored(self):
        self.prompt()
        r = run(self.hooks / "dispatch_guard.py", {"hook_event_name": "PreToolUse", "session_id": self.sid,
                                                   "tool_name": "Bash", "agent_id": "x", "agent_type": "reviewer",
                                                   "tool_input": {"command": "ls"}}, self.args)
        self.assertEqual((r.returncode, r.stdout), (0, ""))

    def test_broken_input_never_blocks_work(self):
        r = subprocess.run([sys.executable, str(self.hooks / "dispatch_guard.py"), *self.args],
                           input="這不是 JSON", capture_output=True, text=True, env=CLEAN_ENV)
        self.assertEqual((r.returncode, r.stdout), (0, ""))


class PluginDispatchGuard(DispatchGuard):
    """外掛那一份：從 plugins/ai-office 自己的資料夾讀組織表。"""
    hooks = PLUGIN_HOOKS
    args = ("--plugin",)

    def test_yields_to_project_hooks(self):
        with tempfile.TemporaryDirectory() as proj:
            (pathlib.Path(proj) / ".claude" / "hooks").mkdir(parents=True)
            (pathlib.Path(proj) / ".claude" / "hooks" / "dispatch_guard.py").write_text("")
            self.prompt()
            self.assertIsNone(self.dispatch("api-engineer", env={"CLAUDE_PROJECT_DIR": proj}))
            self.assertIsNotNone(self.dispatch("api-engineer", env={"CLAUDE_PROJECT_DIR": "/nonexistent"}))


# ---------------------------------------------------------------- 監控事件

class Collector(http.server.BaseHTTPRequestHandler):
    got = []

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        Collector.got.append((self.headers.get("Authorization"), json.loads(body)))
        self.send_response(200)
        self.end_headers()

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

    def send(self, payload, url=True):
        Collector.got = []
        env = {"OFFICE_INGEST_URL": self.url, "OFFICE_INGEST_TOKEN": INGEST} if url else {}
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
            cfg.write_text(json.dumps({"monitor": {"ingest_url": self.url, "ingest_token": INGEST}}))
            Collector.got = []
            r = run(self.hooks / "office_hook.py", {"hook_event_name": "Stop", "session_id": "s1"},
                    self.args, {"OFFICE_CONFIG": str(cfg)})
            self.assertEqual(r.returncode, 0)
            self.assertEqual(len(Collector.got), 1)
            self.assertEqual(Collector.got[0][0], "Bearer " + INGEST)

    def test_personal_config_in_home_folder(self):
        with tempfile.TemporaryDirectory() as home:
            (pathlib.Path(home) / ".claude").mkdir()
            (pathlib.Path(home) / ".claude" / "ai-office.json").write_text(
                json.dumps({"monitor": {"ingest_url": self.url, "ingest_token": INGEST}}))
            Collector.got = []
            env = {"HOME": home, "OFFICE_CONFIG": ""}
            run(self.hooks / "office_hook.py", {"hook_event_name": "Stop", "session_id": "s1"}, self.args, env)
            self.assertEqual(len(Collector.got), 1)

    def test_event_says_where_it_came_from(self):
        Collector.got = []
        env = {"OFFICE_INGEST_URL": self.url, "OFFICE_INGEST_TOKEN": INGEST, "CLAUDE_CODE_ENTRYPOINT": "claude-desktop"}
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

    def open_(self, args=(), env=None):
        e = {"OFFICE_CONFIG": str(self.cfg)}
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
        Collector.got = []
        base = self.url[: -len("/ingest")]
        r = self.open_(("--setup", "--url", base + "/"), {"OFFICE_SETUP_INGEST": INGEST, "OFFICE_SETUP_VIEW": "view-" + "pass-123456"})
        self.assertEqual(r.stdout.splitlines()[0], "OK", r.stdout + r.stderr)
        saved = json.loads(self.cfg.read_text(encoding="utf-8"))["monitor"]
        self.assertEqual((saved["ingest_url"], saved["ingest_token"]), (self.url, INGEST))
        self.assertNotIn(INGEST, r.stdout)
        self.assertNotIn("pass-123456", r.stdout)
        # 只送一包空的事件驗證密碼，不會在畫面上多一個假對話
        self.assertEqual(Collector.got, [("Bearer " + INGEST, {"events": []})])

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

    def test_sensitive_names(self):
        sys.path.insert(0, str(HOOKS))
        import office_config as oc
        for name in (".env", "config/office.json", "office/.dev.vars", "id_rsa", "a/server.pem", ".env.local"):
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
        # 外掛的指令會先試 python3、沒有再用 python（Windows），用 shell 實際跑一次，確認擋人的結束碼有傳回來
        plugin = json.loads((PLUGIN / "hooks" / "hooks.json").read_text(encoding="utf-8"))
        cmd = plugin["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
        self.assertIn("dispatch_guard.py", cmd)
        payload = {"hook_event_name": "PreToolUse", "session_id": f"s-{uuid.uuid4().hex}", "tool_name": "Agent",
                   "tool_input": {"subagent_type": "ai-office:api-engineer"}}
        r = subprocess.run(["bash", "-c", cmd], input=json.dumps(payload), capture_output=True, text=True,
                           env=dict(CLEAN_ENV, CLAUDE_PLUGIN_ROOT=str(PLUGIN)), timeout=60)
        self.assertIn(r.returncode, (0, 2))
        self.assertIn("deny", r.stdout + r.stderr)

    def test_hooks_do_not_need_fcntl(self):
        # Windows 沒有 fcntl：hooks 不能在最上面直接 import 它
        for name in ("office_hook.py", "dispatch_guard.py", "office_config.py", "office_open.py"):
            text = (PLUGIN_HOOKS / name).read_text(encoding="utf-8")
            self.assertNotRegex(text, r"(?m)^import fcntl", name)
            self.assertNotIn('"/tmp/', text, name)


if __name__ == "__main__":
    unittest.main()

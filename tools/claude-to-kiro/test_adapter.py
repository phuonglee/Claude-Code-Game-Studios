import importlib.util
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
REAL_ROOT = HERE.parents[1]


def load(name, file):
  spec = importlib.util.spec_from_file_location(name, file)
  mod = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(mod)
  return mod


adapter = load("kiro_adapter", HERE / "adapter" / "kiro-adapter.py")


class Translate(unittest.TestCase):
  def pre(self, tool, **ti):
    return {"hook_event_name": "PreToolUse", "session_id": "s", "cwd": "/p", "tool_name": tool, "tool_input": ti}

  def test_write(self):
    out = adapter.translate(self.pre("fs_write", path="/p/a.md", text="hi"))
    self.assertEqual((out["tool_name"], out["tool_input"]), ("Write", {"file_path": "/p/a.md", "content": "hi"}))

  def test_str_replace(self):
    out = adapter.translate(self.pre("str_replace", path="/p/a", oldStr="x", newStr="y", replace_all=True))
    self.assertEqual(out["tool_name"], "Edit")
    self.assertEqual(out["tool_input"], {"file_path": "/p/a", "old_string": "x", "new_string": "y", "replace_all": True})

  def test_shell_and_ide_aliases(self):
    for name in ("execute_bash", "executeBash", "shell", "execute_pwsh"):
      out = adapter.translate(self.pre(name, command="git status"))
      self.assertEqual((out["tool_name"], out["tool_input"]), ("Bash", {"command": "git status"}), name)

  def test_read_drops_nulls(self):
    out = adapter.translate(self.pre("read_file", path="/p/a", offset=None, limit=None))
    self.assertEqual(out["tool_input"], {"file_path": "/p/a"})
    out = adapter.translate(self.pre("read_file", path="/p/a", offset=1, limit=50))
    self.assertEqual(out["tool_input"], {"file_path": "/p/a", "offset": 1, "limit": 50})

  def test_other_tools_skipped(self):
    for name in ("glob", "grep", "delete_file", "mcp_x_y", "web_search"):
      self.assertIsNone(adapter.translate(self.pre(name, path="/p/a")), name)

  def test_append(self):
    with tempfile.TemporaryDirectory() as d:
      f = Path(d) / "a.txt"
      f.write_text("one\n")
      pre = adapter.translate(self.pre("fs_append", path=str(f), text="two\n"))
      self.assertEqual(pre["tool_name"], "Edit")
      self.assertEqual(pre["tool_input"]["old_string"], "one\n")
      self.assertEqual(pre["tool_input"]["new_string"], "one\ntwo\n")
      f.write_text("one\ntwo\n")
      post = adapter.translate(dict(self.pre("fs_append", path=str(f), text="two\n"), hook_event_name="PostToolUse"))
      self.assertEqual(post["tool_name"], "Write")
      self.assertEqual(post["tool_input"]["content"], "one\ntwo\n")

  def test_session_events(self):
    self.assertEqual(adapter.translate({"hook_event_name": "SessionStart", "cwd": "/p"})["source"], "startup")
    self.assertEqual(adapter.translate({"hook_event_name": "Stop", "cwd": "/p"})["hook_event_name"], "Stop")

  def test_ide_tool_names(self):
    for name in ("run_command", "runCommand"):
      out = adapter.translate(self.pre(name, command="git commit -m x", description="d"))
      self.assertEqual((out["tool_name"], out["tool_input"]), ("Bash", {"command": "git commit -m x"}), name)
    out = adapter.translate(self.pre("create", path="/p/a.json", content="{}"))
    self.assertEqual((out["tool_name"], out["tool_input"]), ("Write", {"file_path": "/p/a.json", "content": "{}"}))
    out = adapter.translate(self.pre("edit_code", targetFile="/p/a", oldStr="x", newStr="y"))
    self.assertEqual(out["tool_name"], "Edit")
    self.assertEqual(out["tool_input"]["file_path"], "/p/a")
    out = adapter.translate(self.pre("fsWrite", path="/p/a", text="t"))
    self.assertEqual(out["tool_name"], "Write")
    out = adapter.translate(self.pre("strReplace", path="/p/a", oldStr="x", newStr="y"))
    self.assertEqual(out["tool_name"], "Edit")
    out = adapter.translate(self.pre("readFile", path="/p/a"))
    self.assertEqual(out["tool_name"], "Read")

  def test_unknown_names_recognized_by_input_shape(self):
    out = adapter.translate(self.pre("some_future_shell", command="git push -f"))
    self.assertEqual((out["tool_name"], out["tool_input"]), ("Bash", {"command": "git push -f"}))
    out = adapter.translate(self.pre("future_write", path="/p/a", content="c"))
    self.assertEqual(out["tool_name"], "Write")
    out = adapter.translate(self.pre("future_edit", path="/p/a", old_str="x", new_str="y"))
    self.assertEqual(out["tool_name"], "Edit")

  def test_process_and_mcp_tools_are_not_shell(self):
    for name in ("control_process", "get_process_output", "list_processes", "mcp_srv_run"):
      self.assertIsNone(adapter.translate(self.pre(name, command="stop")), name)

  def test_subagent_name_becomes_agent_type(self):
    p = dict(self.pre("fs_write", path="/p/a", text="x"), agent_name="qa-tester")
    self.assertEqual(adapter.translate(p)["agent_type"], "qa-tester")


class Output(unittest.TestCase):
  def test_pre_tool_block_passes_stderr_and_code(self):
    self.assertEqual(adapter.translate_output("", "no\n", 2, "PreToolUse"), ("", "no\n", 2, ""))

  def test_pre_tool_warning_is_queued_not_printed(self):
    j = json.dumps({"systemMessage": "m", "hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": "m"}})
    self.assertEqual(adapter.translate_output(j + "\n", "", 0, "PreToolUse"), ("", "", 0, "m"))

  def test_post_tool_output_is_queued_whatever_the_code(self):
    self.assertEqual(adapter.translate_output("", "broken\n", 2, "PostToolUse"), ("", "", 0, "broken"))
    j = json.dumps({"hookSpecificOutput": {"additionalContext": "advice"}})
    self.assertEqual(adapter.translate_output(j, "", 0, "PostToolUse"), ("", "", 0, "advice"))
    self.assertEqual(adapter.translate_output("", "", 0, "PostToolUse"), ("", "", 0, ""))

  def test_session_start_stdout_passes_through(self):
    self.assertEqual(adapter.translate_output("context\nlines\n", "", 0, "SessionStart"), ("context\nlines\n", "", 0, ""))

  def test_stop_output_discarded(self):
    self.assertEqual(adapter.translate_output("x", "y", 3, "Stop"), ("", "", 0, ""))


class Queue(unittest.TestCase):
  def setUp(self):
    self.tmp = tempfile.TemporaryDirectory()
    self.root = self.tmp.name

  def tearDown(self):
    self.tmp.cleanup()

  def flush(self):
    import io, contextlib
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
      code = adapter.flush(self.root)
    return code, err.getvalue()

  def test_empty_queue_lets_the_agent_stop(self):
    self.assertEqual(self.flush(), (0, ""))

  def test_flush_delivers_once_deduplicated_then_clears(self):
    c = {"hook_event_name": "PostToolUse", "tool_name": "Write", "tool_input": {"file_path": "assets/data/a.json"}}
    adapter.enqueue(self.root, ".claude/hooks/validate-assets.sh", c, "a.json is not valid JSON")
    adapter.enqueue(self.root, ".claude/hooks/validate-assets.sh", c, "a.json is not valid JSON")
    code, err = self.flush()
    self.assertEqual(code, 1)
    self.assertEqual(err.count("a.json is not valid JSON"), 1)
    self.assertIn("[validate-assets after Write on assets/data/a.json]", err)
    self.assertFalse(adapter.queue_path(self.root).exists())
    self.assertEqual(self.flush(), (0, ""))

  def test_long_queue_is_cut(self):
    c = {"tool_name": "Write", "tool_input": {"file_path": "x"}}
    for i in range(50):
      adapter.enqueue(self.root, "h.sh", c, f"message {i} " + "x" * 300)
    code, err = self.flush()
    self.assertEqual(code, 1)
    self.assertLess(len(err), adapter.FLUSH_LIMIT + 200)
    self.assertIn("(cut;", err)


def make_project(tmp):
  proj = Path(tmp) / "proj"
  proj.mkdir()
  shutil.copytree(REAL_ROOT / ".claude", proj / ".claude", ignore=shutil.ignore_patterns("agent-memory", "worktrees"))
  shutil.copy(REAL_ROOT / "project.yaml", proj / "project.yaml")
  (proj / ".kiro" / "hooks").mkdir(parents=True)
  for n in ("kiro-adapter.sh", "kiro-adapter.py"):
    shutil.copy(HERE / "adapter" / n, proj / ".kiro" / "hooks" / n)
  env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
  subprocess.run(["git", "init", "-q"], cwd=proj, check=True, env=env)
  subprocess.run(["git", "add", "-A"], cwd=proj, check=True, env=env)
  subprocess.run(["git", "commit", "-q", "-m", "base"], cwd=proj, check=True, env=env)
  return proj


def run(cmd, payload, cwd, extra_env=None):
  env = dict(os.environ)
  env.pop("CLAUDE_PROJECT_DIR", None)
  env.update(extra_env or {})
  p = subprocess.run(cmd, input=json.dumps(payload), capture_output=True, text=True, cwd=cwd, env=env, timeout=120)
  return p.returncode, p.stdout, p.stderr


@unittest.skipUnless((REAL_ROOT / ".claude/hooks/validate-commit.sh").is_file(), "no real project")
class AgainstRealHooks(unittest.TestCase):
  @classmethod
  def setUpClass(cls):
    cls.tmp = tempfile.TemporaryDirectory()
    cls.proj = make_project(cls.tmp.name)

  @classmethod
  def tearDownClass(cls):
    cls.tmp.cleanup()

  def kiro(self, hook, payload):
    return run(["bash", ".kiro/hooks/kiro-adapter.sh", f".claude/hooks/{hook}.sh"], payload, self.proj)

  def stop(self):
    return run(["bash", ".kiro/hooks/kiro-adapter.sh", "--flush"],
               {"hook_event_name": "Stop", "cwd": str(self.proj), "session_id": "s"}, self.proj)

  def setUp(self):
    q = self.proj / "production" / "session-logs" / "kiro-hook-queue.jsonl"
    if q.exists():
      q.unlink()

  def claude(self, hook, payload):
    return run(["bash", f".claude/hooks/{hook}.sh"], payload, self.proj, {"CLAUDE_PROJECT_DIR": str(self.proj)})

  def test_commit_hook_blocks_corrupt_data_file_in_both(self):
    data = self.proj / "assets" / "data"
    data.mkdir(parents=True, exist_ok=True)
    (data / "bad.json").write_text("{ not json")
    subprocess.run(["git", "add", "assets/data/bad.json"], cwd=self.proj, check=True)
    try:
      claude = self.claude("validate-commit", {"tool_name": "Bash", "tool_input": {"command": 'git commit -m "x"'}})
      kiro = self.kiro("validate-commit", {
        "hook_event_name": "PreToolUse", "cwd": str(self.proj), "session_id": "s",
        "tool_name": "execute_bash",
        "tool_input": {"command": 'git commit -m "x"', "description": "d", "cwd": None, "run_in_background": False, "timeout": None},
      })
      self.assertEqual(claude[0], 2, claude)
      self.assertEqual(kiro[0], 2, kiro)
      self.assertIn("bad.json", kiro[2])
      self.assertEqual(claude[2].strip(), kiro[2].strip())
    finally:
      subprocess.run(["git", "reset", "-q", "assets/data/bad.json"], cwd=self.proj)
      (data / "bad.json").unlink()

  def test_ide_run_command_blocks_corrupt_data_file(self):
    data = self.proj / "assets" / "data"
    data.mkdir(parents=True, exist_ok=True)
    (data / "bad.json").write_text("{ not json")
    subprocess.run(["git", "add", "assets/data/bad.json"], cwd=self.proj, check=True)
    try:
      for name in ("run_command", "runCommand"):
        kiro = self.kiro("validate-commit", {
          "hook_event_name": "PreToolUse", "cwd": str(self.proj), "session_id": "s",
          "tool_name": name, "tool_input": {"command": 'git commit -m "x"', "description": "Commit"},
        })
        self.assertEqual(kiro[0], 2, (name, kiro))
        self.assertIn("bad.json", kiro[2])
    finally:
      subprocess.run(["git", "reset", "-q", "assets/data/bad.json"], cwd=self.proj)
      (data / "bad.json").unlink()

  def test_skipped_tool_is_logged_without_values(self):
    log = self.proj / "production" / "session-logs" / "kiro-adapter.log"
    if log.exists():
      log.unlink()
    kiro = self.kiro("validate-commit", {
      "hook_event_name": "PreToolUse", "cwd": str(self.proj), "tool_name": "grep_search",
      "tool_input": {"query": "SECRET-VALUE"},
    })
    self.assertEqual(kiro, (0, "", ""))
    text = log.read_text()
    self.assertIn('"tool_name": "grep_search"', text)
    self.assertIn('"input_keys": ["query"]', text)
    self.assertNotIn("SECRET-VALUE", text)

  def test_commit_hook_allows_non_commit_command(self):
    kiro = self.kiro("validate-commit", {
      "hook_event_name": "PreToolUse", "cwd": str(self.proj), "tool_name": "execute_bash",
      "tool_input": {"command": "git status"},
    })
    self.assertEqual(kiro[0], 0, kiro)

  def test_write_hook_warning_reaches_agent_at_stop(self):
    content = "modes:\n  rigor: bogus\n"
    claude = self.claude("validate-write", {"tool_name": "Write", "tool_input": {"file_path": "project.yaml", "content": content}})
    kiro = self.kiro("validate-write", {
      "hook_event_name": "PreToolUse", "cwd": str(self.proj), "tool_name": "fs_write",
      "tool_input": {"path": str(self.proj / "project.yaml"), "text": content},
    })
    expected = json.loads(claude[1])["hookSpecificOutput"]["additionalContext"]
    self.assertTrue(expected, "the fixture must produce a warning")
    self.assertEqual(kiro, (0, "", ""))  # Kiro would drop it, so nothing is printed
    code, out, err = self.stop()
    self.assertEqual(code, 1)
    self.assertIn(expected.strip(), err)

  def test_edit_translation_matches_claude(self):
    old = (self.proj / "project.yaml").read_text()
    first = old.split("\n", 1)[0]
    claude = self.claude("validate-write", {"tool_name": "Edit", "tool_input": {
      "file_path": "project.yaml", "old_string": first, "new_string": "# changed", "replace_all": False}})
    kiro = self.kiro("validate-write", {
      "hook_event_name": "PreToolUse", "cwd": str(self.proj), "tool_name": "str_replace",
      "tool_input": {"path": str(self.proj / "project.yaml"), "oldStr": first, "newStr": "# changed", "replace_all": False},
    })
    self.assertEqual(claude[0], kiro[0])
    expected = json.loads(claude[1])["hookSpecificOutput"]["additionalContext"].strip() if claude[1].strip() else ""
    code, out, err = self.stop()
    if expected:
      self.assertEqual(code, 1)
      self.assertIn(expected, err)
    else:
      self.assertEqual((code, err), (0, ""))

  def test_broken_json_write_reaches_agent_at_stop(self):
    data = self.proj / "assets" / "data"
    data.mkdir(parents=True, exist_ok=True)
    f = data / "ccgs_hooktest.json"
    f.write_text("{ not json")
    try:
      claude = self.claude("validate-assets", {"tool_name": "Write", "tool_input": {"file_path": str(f), "content": "{ not json"}})
      self.assertEqual(claude[0], 2)
      kiro = self.kiro("validate-assets", {
        "hook_event_name": "PostToolUse", "cwd": str(self.proj), "tool_name": "fs_write",
        "tool_input": {"path": str(f), "text": "{ not json"}, "tool_response": "Created",
      })
      self.assertEqual(kiro, (0, "", ""))
      code, out, err = self.stop()
      self.assertEqual(code, 1)
      self.assertIn("is not valid JSON", err)
      self.assertIn(claude[2].strip().split("\n")[1].strip(), err)
      self.assertEqual(self.stop(), (0, "", ""))
    finally:
      f.unlink()

  def test_read_hook_refuses_big_design_doc_unless_bounded(self):
    d = self.proj / "design"
    d.mkdir(exist_ok=True)
    big = d / "big.md"
    big.write_text("# Title\n\n" + ("A line of design text that is fairly long.\n" * 3000))
    try:
      refused = self.kiro("validate-read", {
        "hook_event_name": "PreToolUse", "cwd": str(self.proj), "tool_name": "read_file",
        "tool_input": {"path": str(big), "offset": None, "limit": None},
      })
      self.assertEqual(refused[0], 2, refused)
      self.assertIn("Read refused", refused[2])
      bounded = self.kiro("validate-read", {
        "hook_event_name": "PreToolUse", "cwd": str(self.proj), "tool_name": "read_file",
        "tool_input": {"path": str(big), "offset": 1, "limit": 100},
      })
      self.assertEqual(bounded[0], 0, bounded)
      other = self.kiro("validate-read", {
        "hook_event_name": "PreToolUse", "cwd": str(self.proj), "tool_name": "grep", "tool_input": {"pattern": "x"},
      })
      self.assertEqual(other, (0, "", ""))
    finally:
      big.unlink()

  def test_session_start_prints_context(self):
    kiro = self.kiro("session-start", {"hook_event_name": "SessionStart", "cwd": str(self.proj), "session_id": "s"})
    self.assertEqual(kiro[0], 0, kiro)
    self.assertIn("Session Context", kiro[1])

  def test_stop_hook_is_silent_and_writes_log(self):
    state = self.proj / "production" / "session-state"
    state.mkdir(parents=True, exist_ok=True)
    (state / "active.md").write_text("# checkpoint\n")
    kiro = self.kiro("session-stop", {"hook_event_name": "Stop", "cwd": str(self.proj), "session_id": "s"})
    self.assertEqual(kiro, (0, "", ""))
    log = self.proj / "production" / "session-logs" / "session-log.md"
    self.assertTrue(log.is_file() and "# checkpoint" in log.read_text())

  def test_missing_script_is_skipped_not_fatal(self):
    kiro = self.kiro("does-not-exist", {"hook_event_name": "SessionStart", "cwd": str(self.proj)})
    self.assertEqual(kiro[0], 0)
    self.assertIn("not found", kiro[2])


if __name__ == "__main__":
  unittest.main()

import io
import contextlib
import json
import tempfile
import unittest
from pathlib import Path

import convert


def run_main(*args):
  buf, err = io.StringIO(), io.StringIO()
  with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(err):
    code = convert.main(list(args))
  return code, buf.getvalue()


class Frontmatter(unittest.TestCase):
  def test_scalars_and_lists(self):
    fm = 'name: a\ndescription: "x: y"\ntools: Read, Write\npaths:\n  - "src/**"\n  - docs/**\nskills: [one, two]'
    data, raw = convert.parse_frontmatter(fm)
    self.assertEqual(data["name"], "a")
    self.assertEqual(data["description"], "x: y")
    self.assertEqual(raw["description"], '"x: y"')
    self.assertEqual(data["paths"], ["src/**", "docs/**"])
    self.assertEqual(data["skills"], ["one", "two"])

  def test_split(self):
    fm, body = convert.split_frontmatter("---\na: 1\n---\nhello\n")
    self.assertEqual(fm, "a: 1")
    self.assertEqual(body, "hello\n")
    self.assertEqual(convert.split_frontmatter("no front"), ("", "no front"))


class Braces(unittest.TestCase):
  def test_expand(self):
    self.assertEqual(convert.expand_braces("a/*.c"), ["a/*.c"])
    self.assertEqual(
      convert.expand_braces("Assets/**/{Gameplay,gameplay}/**/*.cs"),
      ["Assets/**/Gameplay/**/*.cs", "Assets/**/gameplay/**/*.cs"],
    )
    self.assertEqual(
      sorted(convert.expand_braces("S/{A,a}/**/*.{h,cpp}")),
      ["S/A/**/*.cpp", "S/A/**/*.h", "S/a/**/*.cpp", "S/a/**/*.h"],
    )


def make_project(root):
  (root / ".claude" / "rules").mkdir(parents=True)
  (root / "CLAUDE.md").write_text("# T\n\n@.claude/docs/x.md\n\ntext\n")
  (root / ".claude" / "rules" / "gameplay.md").write_text(
    '---\npaths:\n  - "src/g/**"\n  - "A/{B,b}/*.cs"\n---\n\n# Rules\n- one\n'
  )
  (root / ".claude" / "rules" / "plain.md").write_text("# Plain\n")


class Steering(unittest.TestCase):
  def setUp(self):
    self.tmp = tempfile.TemporaryDirectory()
    self.root = Path(self.tmp.name)
    make_project(self.root)

  def tearDown(self):
    self.tmp.cleanup()

  def test_claude_md_imports(self):
    out = convert.generate(self.root)
    text = out[".kiro/steering/project.md"]
    self.assertIn("inclusion: always", text)
    self.assertIn("#[[file:.claude/docs/x.md]]", text)
    self.assertNotIn("\n@.claude", text)

  def test_rules_become_filematch(self):
    out = convert.generate(self.root)
    text = out[".kiro/steering/rule-gameplay.md"]
    self.assertIn("inclusion: fileMatch", text)
    line = [l for l in text.split("\n") if l.startswith("fileMatchPattern:")][0]
    self.assertEqual(json.loads(line.split(": ", 1)[1]), ["src/g/**", "A/B/*.cs", "A/b/*.cs"])
    self.assertIn("inclusion: always", out[".kiro/steering/rule-plain.md"])

  def test_tool_mapping_present(self):
    out = convert.generate(self.root)
    self.assertIn("AskUserQuestion", out[".kiro/steering/kiro-tool-mapping.md"])

  def test_check_detects_drift(self):
    self.assertEqual(run_main("--root", str(self.root))[0], 0)
    self.assertEqual(run_main("--root", str(self.root), "--check")[0], 0)
    target = self.root / ".kiro/steering/rule-plain.md"
    target.write_text(target.read_text() + "hand edit\n")
    code, out = run_main("--root", str(self.root), "--check")
    self.assertEqual(code, 1)
    self.assertIn("changed  .kiro/steering/rule-plain.md", out)

  def test_check_detects_missing_and_orphan(self):
    run_main("--root", str(self.root))
    (self.root / ".kiro/steering/rule-plain.md").unlink()
    code, out = run_main("--root", str(self.root), "--check")
    self.assertEqual(code, 1)
    self.assertIn("missing  .kiro/steering/rule-plain.md", out)
    run_main("--root", str(self.root))
    (self.root / ".claude/rules/plain.md").unlink()
    code, out = run_main("--root", str(self.root), "--check")
    self.assertIn("orphan   .kiro/steering/rule-plain.md", out)

  def test_idempotent(self):
    run_main("--root", str(self.root))
    first = {p: p.read_text() for p in (self.root / ".kiro").rglob("*") if p.is_file()}
    code, out = run_main("--root", str(self.root))
    self.assertIn("0 written", out)
    second = {p: p.read_text() for p in (self.root / ".kiro").rglob("*") if p.is_file()}
    self.assertEqual(first, second)

  def test_claude_dir_untouched(self):
    before = {p: p.read_text() for p in (self.root / ".claude").rglob("*") if p.is_file()}
    run_main("--root", str(self.root))
    after = {p: p.read_text() for p in (self.root / ".claude").rglob("*") if p.is_file()}
    self.assertEqual(before, after)


SKILL_SRC = (
  '---\nname: demo\ndescription: "Does a thing. Use when asked."\nargument-hint: "[x]"\n'
  'user-invocable: true\nallowed-tools: Read, Bash(bash .claude/scripts/a.sh *)\nmodel: sonnet\n---\n\n'
  '!`bash "${CLAUDE_SKILL_DIR}/../../hooks/yaml-helper.sh" resolve_config --keys automation`\n\n'
  'Resolved above.\nArg: `$ARGUMENTS` here.\nRead `references/a.md`. Dir ${CLAUDE_SKILL_DIR}/x.\n'
)


class Skills(unittest.TestCase):
  def setUp(self):
    self.tmp = tempfile.TemporaryDirectory()
    self.root = Path(self.tmp.name)
    make_project(self.root)
    d = self.root / ".claude/skills/demo"
    (d / "references").mkdir(parents=True)
    (d / "SKILL.md").write_text(SKILL_SRC)
    (d / "references/a.md").write_text("see ${CLAUDE_SKILL_DIR}/b\n")
    (d / "CONTRACT.md").write_text("contract\n")
    m = self.root / ".claude/skills/hot"
    (m / "references").mkdir(parents=True)
    (m / "SKILL.md").write_text(
      '---\nname: hot\ndescription: "Risky."\ndisable-model-invocation: true\n---\nRead `references/r.md` and CONTRACT.md.\n'
    )
    (m / "references/r.md").write_text("r\n")

  def tearDown(self):
    self.tmp.cleanup()

  def test_skill_frontmatter_and_body(self):
    out = convert.generate(self.root)
    text = out[".kiro/skills/demo/SKILL.md"]
    fm, body = convert.split_frontmatter(text)
    data, _ = convert.parse_frontmatter(fm)
    self.assertEqual(data["name"], "demo")
    self.assertNotIn("allowed-tools", fm)
    self.assertNotIn("user-invocable", fm)
    self.assertIn("argument-hint", fm)
    self.assertIn("```bash\nbash \".claude/hooks/yaml-helper.sh\" resolve_config --keys automation\n```", body)
    self.assertNotIn("${CLAUDE_SKILL_DIR}", text)
    self.assertNotIn("$ARGUMENTS", text)
    self.assertNotIn("\n!`", text)
    self.assertIn(".claude/skills/demo/x", body)

  def test_skill_support_files_copied(self):
    out = convert.generate(self.root)
    self.assertEqual(out[".kiro/skills/demo/references/a.md"], "see .claude/skills/demo/b\n")
    self.assertEqual(out[".kiro/skills/demo/CONTRACT.md"], "contract\n")

  def test_manual_skill_becomes_manual_steering(self):
    out = convert.generate(self.root)
    self.assertNotIn(".kiro/skills/hot/SKILL.md", out)
    text = out[".kiro/steering/hot.md"]
    self.assertIn("inclusion: manual", text)
    self.assertIn(".claude/skills/hot/references/r.md", text)
    self.assertIn(".claude/skills/hot/CONTRACT.md", text)

  def test_each_skill_in_exactly_one_place(self):
    out = convert.generate(self.root)
    for name in ("demo", "hot"):
      places = [k for k in out if k in (f".kiro/skills/{name}/SKILL.md", f".kiro/steering/{name}.md")]
      self.assertEqual(len(places), 1, name)


REAL_ROOT = Path(__file__).resolve().parents[2]


@unittest.skipUnless((REAL_ROOT / ".claude/skills").is_dir(), "no real project")
class RealSkills(unittest.TestCase):
  @classmethod
  def setUpClass(cls):
    cls.out = convert.generate(REAL_ROOT)
    cls.sources = sorted(p.parent.name for p in (REAL_ROOT / ".claude/skills").glob("*/SKILL.md"))

  def test_every_skill_present_once(self):
    self.assertEqual(len(self.sources), 74)
    for name in self.sources:
      places = [k for k in self.out if k in (f".kiro/skills/{name}/SKILL.md", f".kiro/steering/{name}.md")]
      self.assertEqual(len(places), 1, name)

  def test_skill_files_valid(self):
    allowed = {"name", "description", "license", "compatibility", "metadata"}
    for name in self.sources:
      key = f".kiro/skills/{name}/SKILL.md"
      if key not in self.out:
        continue
      fm, body = convert.split_frontmatter(self.out[key])
      data, _ = convert.parse_frontmatter(fm)
      self.assertEqual(data["name"], name)
      self.assertRegex(name, r"^[a-z0-9-]{1,64}$")
      self.assertLessEqual(len(data["description"]), 1024, name)
      self.assertGreater(len(data["description"]), 0, name)
      self.assertEqual(set(data) - allowed, set(), name)
      self.assertLess(len(self.out[key]), 30000, name)

  def test_no_claude_only_syntax_left(self):
    for key, text in self.out.items():
      if key.endswith("kiro-tool-mapping.md"):
        continue  # explains the old names on purpose
      if key.startswith(".kiro/skills/") or key.startswith(".kiro/steering/"):
        self.assertNotIn("${CLAUDE_SKILL_DIR}", text, key)
        self.assertNotIn("$ARGUMENTS", text, key)
        self.assertNotRegex(text, r"(?m)^!`", key)


class AgentMapping(unittest.TestCase):
  def test_map_tools(self):
    self.assertEqual(convert.map_tools("Read, Glob, Grep, Write, Edit, Bash"), ["read", "write", "shell"])
    self.assertEqual(convert.map_tools("Read, WebSearch, Agent"), ["read", "web", "subagent"])
    with self.assertRaises(ValueError):
      convert.map_tools("Read, Telepathy")


@unittest.skipUnless((REAL_ROOT / ".claude/agents").is_dir(), "no real project")
class RealAgents(unittest.TestCase):
  @classmethod
  def setUpClass(cls):
    cls.out = convert.generate(REAL_ROOT)
    cls.sources = sorted((REAL_ROOT / ".claude/agents").glob("*.md"))

  def test_all_present_and_named(self):
    self.assertEqual(len(self.sources), 49)
    for src in self.sources:
      key = f".kiro/agents/{src.name}"
      self.assertIn(key, self.out)
      fm, body = convert.split_frontmatter(self.out[key])
      data, _ = convert.parse_frontmatter(fm)
      self.assertEqual(data["name"], src.stem)
      self.assertTrue(data["description"])
      self.assertGreater(len(body.strip()), 200, src.name)
      for forbidden in ("maxTurns", "isolation", "memory:", "model:", "disallowedTools"):
        self.assertNotIn(forbidden, fm, src.name)

  def test_shell_follows_bash(self):
    for src in self.sources:
      sfm, _ = convert.split_frontmatter(src.read_text())
      sdata, _ = convert.parse_frontmatter(sfm)
      fm, _ = convert.split_frontmatter(self.out[f".kiro/agents/{src.name}"])
      data, _ = convert.parse_frontmatter(fm)
      has_bash = "Bash" in sdata["tools"]
      self.assertEqual("shell" in json.loads(fm.split("tools: ")[1].split("\n")[0]), has_bash, src.name)
      if "Bash" in sdata.get("disallowedTools", ""):
        self.assertFalse(has_bash, src.name)
        self.assertIn('excludedTools: ["shell"]', fm, src.name)

  def test_memory_and_skills_resources(self):
    for src in self.sources:
      sfm, _ = convert.split_frontmatter(src.read_text())
      sdata, _ = convert.parse_frontmatter(sfm)
      text = self.out[f".kiro/agents/{src.name}"]
      has_mem = f"file://.claude/agent-memory/{src.stem}/*.md" in text
      self.assertEqual(has_mem, sdata.get("memory") == "project", src.name)
      for skill in sdata.get("skills", []):
        self.assertTrue(
          f"skill://.kiro/skills/{skill}/SKILL.md" in text or f"file://.kiro/steering/{skill}.md" in text,
          (src.name, skill),
        )


import importlib.util


def load_installer():
  spec = importlib.util.spec_from_file_location("install_permissions", Path(__file__).parent / "install-permissions.py")
  mod = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(mod)
  return mod


@unittest.skipUnless((REAL_ROOT / ".claude/settings.json").is_file(), "no real project")
class RealPermissions(unittest.TestCase):
  @classmethod
  def setUpClass(cls):
    cls.out = convert.generate(REAL_ROOT)
    cls.text = cls.out[convert.PERMISSIONS_FILE]
    cls.settings = json.loads((REAL_ROOT / ".claude/settings.json").read_text())["permissions"]

  def test_every_deny_pattern_has_a_rule(self):
    for entry in self.settings["deny"]:
      tool, pattern = entry.split("(", 1)
      pattern = pattern[:-1]
      self.assertIn(json.dumps(pattern, ensure_ascii=False), self.text, entry)

  def test_deny_comes_first_and_capabilities_map(self):
    self.assertLess(self.text.index("effect: deny"), self.text.index("effect: allow"))
    self.assertIn("capability: fs_read\n    effect: deny", self.text)
    self.assertIn('"**/.env*"', self.text)
    self.assertIn("capability: fs_write\n    effect: deny", self.text)
    self.assertIn('"git push --force*"', self.text)
    self.assertIn('"rm -rf *"', self.text)

  def test_broad_godot_allow_not_granted(self):
    allow = self.text.split("effect: allow", 1)[1]
    self.assertNotIn('"godot *"', allow)
    self.assertIn('"godot --version"', allow)

  def test_counts_match(self):
    deny_unique = len(set(self.settings["deny"]) - {e for e in self.settings["deny"] if e.startswith("PowerShell(") and e.replace("PowerShell(", "Bash(", 1) in self.settings["deny"]})
    n_rules = sum(1 for l in self.text.split("\n") if l.startswith("      - "))
    self.assertGreaterEqual(n_rules, deny_unique)


class Installer(unittest.TestCase):
  def setUp(self):
    self.mod = load_installer()
    self.tmp = tempfile.TemporaryDirectory()
    self.home = Path(self.tmp.name) / "home"
    self.root = Path(self.tmp.name) / "proj"
    (self.root / ".kiro").mkdir(parents=True)
    (self.root / convert.PERMISSIONS_FILE).write_text(
      "# header\nrules:\n  - capability: shell\n    effect: deny\n    match:\n      - \"rm -rf *\"\n"
    )
    self.dest = self.home / ".kiro/workspace-roots" / self.mod.workspace_hash(self.root) / "permissions.yaml"

  def tearDown(self):
    self.tmp.cleanup()

  def run_inst(self, *extra):
    return self.mod.main(["--root", str(self.root), "--home", str(self.home), *extra])

  def test_hash_is_sha256_prefix_of_path(self):
    self.assertEqual(self.mod.workspace_hash(Path("/home/fuonglee/Work")), "db6a45dcc50188f5")

  def test_dry_run_writes_nothing(self):
    with contextlib.redirect_stdout(io.StringIO()):
      self.assertEqual(self.run_inst(), 0)
    self.assertFalse(self.dest.exists())

  def test_apply_keeps_trust_and_user_rules_and_is_idempotent(self):
    self.dest.parent.mkdir(parents=True)
    self.dest.write_text("rules:\n  - capability: shell\n    effect: allow\n    match:\n      - \"make *\"\nworkspaceTrusted: true\n")
    with contextlib.redirect_stdout(io.StringIO()):
      self.assertEqual(self.run_inst("--apply"), 0)
      first = self.dest.read_text()
      self.assertEqual(self.run_inst("--apply"), 0)
    self.assertEqual(first, self.dest.read_text())
    self.assertIn("workspaceTrusted: true", first)
    self.assertIn('"make *"', first)
    self.assertIn('"rm -rf *"', first)
    self.assertEqual(first.count(self.mod.MARK_BEGIN), 1)
    self.assertEqual(first.count("rules:"), 1)

  def test_empty_rules_file(self):
    self.dest.parent.mkdir(parents=True)
    self.dest.write_text("rules: []\nworkspaceTrusted: true\n")
    with contextlib.redirect_stdout(io.StringIO()):
      self.assertEqual(self.run_inst("--apply"), 0)
    text = self.dest.read_text()
    self.assertNotIn("[]", text)
    self.assertIn("workspaceTrusted: true", text)
    self.assertEqual(oct(self.dest.stat().st_mode & 0o777), "0o600")


@unittest.skipUnless((REAL_ROOT / ".claude/settings.json").is_file(), "no real project")
class RealHooks(unittest.TestCase):
  @classmethod
  def setUpClass(cls):
    cls.out = convert.generate(REAL_ROOT)
    cls.cfg = json.loads(cls.out[".kiro/hooks/ccgs-hooks.json"])

  def test_expected_hooks(self):
    names = [h["name"] for h in self.cfg["hooks"] if not h["name"].startswith("deliver-hook-messages")]
    self.assertEqual(len(names), 11)
    flush = [h for h in self.cfg["hooks"] if h["name"].startswith("deliver-hook-messages")]
    self.assertEqual(sorted(h["trigger"] for h in flush), ["Stop", "SubagentStop"])
    for h in flush:
      self.assertEqual(h["action"]["command"], "bash .kiro/hooks/kiro-adapter.sh --flush")
    for skipped in convert.SKIPPED_HOOKS:
      self.assertNotIn(skipped, names)
    self.assertEqual(self.cfg["version"], "v1")

  def test_every_hook_script_exists_and_is_wired_once(self):
    names = [h["name"] for h in self.cfg["hooks"]]
    self.assertEqual(len(names), len(set(names)))
    for h in self.cfg["hooks"]:
      if h["name"].startswith("deliver-hook-messages"):
        continue
      self.assertTrue((REAL_ROOT / ".claude/hooks" / (h["name"] + ".sh")).is_file(), h["name"])
      self.assertEqual(h["action"]["command"], f"bash .kiro/hooks/kiro-adapter.sh .claude/hooks/{h['name']}.sh")
      self.assertIn(h["trigger"], {"SessionStart", "PreToolUse", "PostToolUse", "PreCompact", "Stop"})
      self.assertGreater(h["timeout"], 0)

  def test_every_settings_hook_is_converted_or_listed_as_skipped(self):
    settings = json.loads((REAL_ROOT / ".claude/settings.json").read_text())["hooks"]
    wired = {h["name"] for h in self.cfg["hooks"]}
    for event, groups in settings.items():
      for g in groups:
        for h in g["hooks"]:
          script = h["command"].split(".claude/hooks/")[1].split(".sh")[0]
          self.assertTrue(script in wired or script in convert.SKIPPED_HOOKS or event in convert.SKIPPED_EVENTS, (event, script))

  def test_matchers_use_category_tags(self):
    by = {h["name"]: h for h in self.cfg["hooks"]}
    self.assertEqual(by["validate-commit"]["matcher"], "shell")
    self.assertEqual(by["validate-write"]["matcher"], "write")
    self.assertEqual(by["validate-read"]["matcher"], "read")
    self.assertNotIn("matcher", by["session-start"])

  def test_adapter_files_shipped(self):
    self.assertIn(".kiro/hooks/kiro-adapter.sh", self.out)
    self.assertIn(".kiro/hooks/kiro-adapter.py", self.out)


if __name__ == "__main__":
  unittest.main()

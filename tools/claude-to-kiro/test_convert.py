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


if __name__ == "__main__":
  unittest.main()

#!/usr/bin/env python3
"""Install the generated Kiro permission rules for this project.

Kiro reads workspace permissions from
  ~/.kiro/workspace-roots/<sha256(project path)[:16]>/permissions.yaml
which is outside the repository (a repository cannot grant itself permissions).
This copies the rules from .kiro/permissions.workspace.yaml into that file as a
managed block. Rules you saved yourself ("Always allow") and `workspaceTrusted`
are kept. Running it again replaces only the managed block.

Usage:
  python3 tools/claude-to-kiro/install-permissions.py            show what would change
  python3 tools/claude-to-kiro/install-permissions.py --apply    write it
  options: --root DIR (project), --home DIR (default ~)
"""

import argparse
import hashlib
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from convert import MARK_BEGIN, MARK_END, PERMISSIONS_FILE  # noqa: E402


def workspace_hash(root):
  return hashlib.sha256(str(root).encode()).hexdigest()[:16]


def managed_block(source_text):
  rules = source_text.split("\nrules:\n", 1)
  if len(rules) != 2:
    raise ValueError("no `rules:` section in the generated file")
  return [MARK_BEGIN] + rules[1].rstrip("\n").split("\n") + [MARK_END]


def merge(existing, block):
  """Return the new file text: existing content with the managed block in `rules:`."""
  lines = existing.split("\n") if existing else []
  # Drop an earlier managed block.
  if MARK_BEGIN in lines and MARK_END in lines:
    a, b = lines.index(MARK_BEGIN), lines.index(MARK_END)
    del lines[a : b + 1]
  idx = next((i for i, l in enumerate(lines) if l.startswith("rules:")), None)
  if idx is None:
    lines = ["rules:"] + block + [l for l in lines if l.strip()]
    return "\n".join(lines) + "\n"
  if lines[idx].strip() == "rules: []":
    lines[idx] = "rules:"
  elif lines[idx].strip() != "rules:":
    raise ValueError(f"cannot read the existing `rules` line: {lines[idx]!r}")
  lines[idx + 1 : idx + 1] = block
  return "\n".join(l for l in lines if l is not None).rstrip("\n") + "\n"


def main(argv=None):
  ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
  ap.add_argument("--apply", action="store_true")
  ap.add_argument("--root", default=None)
  ap.add_argument("--home", default=None)
  args = ap.parse_args(argv)
  root = Path(args.root).resolve() if args.root else Path(__file__).resolve().parents[2]
  home = Path(args.home).expanduser() if args.home else Path.home()
  src = root / PERMISSIONS_FILE
  if not src.is_file():
    print(f"install-permissions: {src} not found; run convert.py first", file=sys.stderr)
    return 2
  dest = home / ".kiro" / "workspace-roots" / workspace_hash(root) / "permissions.yaml"
  existing = dest.read_text() if dest.is_file() else ""
  try:
    new = merge(existing, managed_block(src.read_text()))
  except ValueError as e:
    print(f"install-permissions: {e}", file=sys.stderr)
    return 1
  n = sum(1 for l in new.split("\n") if l.startswith("  - capability:"))
  print(f"target: {dest}")
  print(f"rules in the file after install: {n}")
  if new == existing:
    print("already up to date")
    return 0
  if not args.apply:
    print("dry run; add --apply to write it")
    return 0
  dest.parent.mkdir(parents=True, exist_ok=True)
  tmp = dest.with_suffix(".tmp")
  tmp.write_text(new)
  tmp.replace(dest)
  dest.chmod(0o600)
  print("written")
  return 0


if __name__ == "__main__":
  sys.exit(main())

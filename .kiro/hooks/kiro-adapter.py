#!/usr/bin/env python3
"""Run a Claude Code hook script from a Kiro hook.

Usage (from a .kiro/hooks/*.json command, working directory = project root):
  bash .kiro/hooks/kiro-adapter.sh .claude/hooks/validate-write.sh

Kiro sends a payload on stdin that differs from Claude Code's:
  tool names   fs_write / str_replace / execute_bash / read_file
  fields       path, text, oldStr, newStr  (Claude: file_path, content, old_string, new_string)
This script rewrites the payload into Claude's shape, runs the original hook
unchanged, and rewrites its answer back:
  exit 2            blocks the tool in both; stderr goes back to the agent
  exit 0, JSON out  Claude's hookSpecificOutput.additionalContext is printed as
                    plain text, which Kiro adds to the agent's context
  Stop event        output is discarded (the Claude hook is registered async)

Standard library only. Generated copy: edit tools/claude-to-kiro/adapter/.
"""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

DROP_FIELDS_WHEN_NULL = ("offset", "limit")


def norm(name):
  return re.sub(r"[^a-z0-9]", "", str(name or "").lower())


WRITE = {"fswrite", "write", "createfile", "writefile"}
APPEND = {"fsappend", "append"}
REPLACE = {"strreplace", "replace", "edit"}
SHELL = {"executebash", "executecmd", "executepwsh", "shell", "bash"}
READ = {"readfile", "fsread", "read", "readcode"}


def pick(d, *names):
  for n in names:
    if n in d and d[n] is not None:
      return d[n]
  return None


def read_text(path):
  try:
    return Path(path).read_text(errors="replace")
  except OSError:
    return None


def tool_payload(payload, event):
  """The Claude `tool_name`/`tool_input` for a Kiro tool call, or None when
  this is a tool the Claude hook never saw (glob, grep, delete, MCP...)."""
  name = norm(payload.get("tool_name"))
  ti = payload.get("tool_input") or {}
  path = pick(ti, "path", "file_path", "filePath")

  if name in WRITE:
    content = pick(ti, "text", "content", "fileText", "file_text")
    return "Write", {"file_path": path, "content": content if content is not None else ""}

  if name in APPEND:
    text = pick(ti, "text", "content") or ""
    current = read_text(path) if path else None
    if event == "PostToolUse":
      return "Write", {"file_path": path, "content": current if current is not None else text}
    if not current:
      return "Write", {"file_path": path, "content": text}
    # Before the call, an append is an edit that turns the whole current
    # content into itself plus the new text.
    return "Edit", {"file_path": path, "old_string": current, "new_string": current + text, "replace_all": False}

  if name in REPLACE:
    return "Edit", {
      "file_path": path,
      "old_string": pick(ti, "oldStr", "old_str", "old_string", "oldString") or "",
      "new_string": pick(ti, "newStr", "new_str", "new_string", "newString") or "",
      "replace_all": bool(pick(ti, "replace_all", "replaceAll")),
    }

  if name in SHELL:
    return "Bash", {"command": pick(ti, "command", "cmd") or ""}

  if name in READ:
    out = {"file_path": path}
    for k in DROP_FIELDS_WHEN_NULL:
      v = pick(ti, k)
      if v is not None:
        out[k] = v
    return "Read", out

  return None


def translate(payload):
  """Kiro payload -> Claude payload, or None to skip the hook."""
  event = payload.get("hook_event_name") or ""
  out = {
    "session_id": payload.get("session_id", ""),
    "cwd": payload.get("cwd", ""),
    "hook_event_name": {"PermissionRequest": "PreToolUse"}.get(event, event),
    "transcript_path": "",
  }
  agent = payload.get("agent_name") or payload.get("agent_id")
  if agent:
    out["agent_type"] = payload.get("agent_name") or ""
    out["agent_id"] = payload.get("agent_id") or ""

  if event in ("PreToolUse", "PostToolUse"):
    mapped = tool_payload(payload, event)
    if mapped is None:
      return None
    out["tool_name"], out["tool_input"] = mapped
    if event == "PostToolUse":
      out["tool_response"] = payload.get("tool_response", "")
  elif event == "SessionStart":
    out["source"] = payload.get("source") or "startup"
  elif event == "Stop":
    out["stop_hook_active"] = False
  return out


def project_root(payload):
  cwd = payload.get("cwd") or os.getcwd()
  for candidate in (cwd, os.getcwd()):
    p = Path(candidate)
    if (p / "project.yaml").is_file() or (p / ".claude").is_dir():
      return str(p)
  return cwd


def translate_output(stdout, stderr, code, event):
  """Return (stdout_text, stderr_text, exit_code) for Kiro."""
  if event == "Stop":
    return "", "", 0
  if code != 0:
    msg = stderr.strip() or stdout.strip()
    return "", msg + ("\n" if msg else ""), code
  text, notes = "", []
  body = stdout.strip()
  if body:
    try:
      data = json.loads(body)
    except ValueError:
      data = None
    if isinstance(data, dict):
      hso = data.get("hookSpecificOutput") or {}
      if hso.get("additionalContext"):
        text = str(hso["additionalContext"])
      elif data.get("systemMessage"):
        notes.append(str(data["systemMessage"]))
    else:
      text = body
  if stderr.strip():
    notes.append(stderr.strip())
  return (text + "\n" if text else ""), ("\n".join(notes) + "\n" if notes else ""), 0


def main(argv):
  if len(argv) != 2:
    print("usage: kiro-adapter.py <claude-hook-script>", file=sys.stderr)
    return 0
  script = argv[1]
  raw = sys.stdin.read()
  try:
    payload = json.loads(raw) if raw.strip() else {}
  except ValueError:
    print("kiro-adapter: the hook payload was not JSON; hook skipped", file=sys.stderr)
    return 0
  event = payload.get("hook_event_name") or ""
  claude = translate(payload)
  if claude is None:
    return 0
  root = project_root(payload)
  if not Path(root, script).is_file():
    print(f"kiro-adapter: {script} not found under {root}; hook skipped", file=sys.stderr)
    return 0
  env = dict(os.environ, CLAUDE_PROJECT_DIR=root)
  proc = subprocess.run(
    ["bash", script], input=json.dumps(claude), capture_output=True, text=True, cwd=root, env=env
  )
  out, err, code = translate_output(proc.stdout, proc.stderr, proc.returncode, event)
  sys.stdout.write(out)
  sys.stderr.write(err)
  return code


if __name__ == "__main__":
  sys.exit(main(sys.argv))

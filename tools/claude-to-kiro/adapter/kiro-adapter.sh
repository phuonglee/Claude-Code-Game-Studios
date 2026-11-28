#!/bin/bash
# Launcher for kiro-adapter.py: finds a Python 3 and hands over stdin and the
# hook script path. Without Python the hook is skipped with a visible note
# instead of failing the tool call.
#
#   bash .kiro/hooks/kiro-adapter.sh .claude/hooks/validate-write.sh
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
for py in python3 python; do
  if command -v "$py" >/dev/null 2>&1 && "$py" -c 'import sys; sys.exit(sys.version_info[0] != 3)' 2>/dev/null; then
    exec "$py" "$here/kiro-adapter.py" "$@"
  fi
done
echo "kiro-adapter: Python 3 was not found on PATH, so the hook $1 did not run." >&2
exit 0

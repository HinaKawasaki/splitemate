#!/usr/bin/env bash
# 启动 SplitMate 的 HTML 页面 WebUI（项目/方案/计数/过程/A4；不提供 /api）。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
NEED="flask PIL"

has_all_deps() {
  "$1" -c "import importlib.util as u, sys; sys.exit(0 if all(u.find_spec(m) for m in '$NEED'.split()) else 1)" 2>/dev/null
}

PYTHON=""
for candidate in "${SPLITEMATE_PYTHON:-}" "$ROOT/.venv/bin/python" "python3"; do
  [ -n "$candidate" ] || continue
  if command -v "$candidate" >/dev/null 2>&1 && has_all_deps "$candidate"; then
    PYTHON="$candidate"
    break
  fi
done

if [ -z "$PYTHON" ]; then
  echo "找不到同时装了 ${NEED// / 和 } 的 Python。" >&2
  exit 1
fi

echo "使用解释器：$PYTHON"
exec "$PYTHON" "$ROOT/server/web_app.py" "$@"

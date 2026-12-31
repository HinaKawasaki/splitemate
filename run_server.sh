#!/usr/bin/env bash
# 启动 SplitMate 纯数据 API 服务端（/api）
#
# 解释器解析顺序：$SPLITEMATE_PYTHON -> $ROOT/.venv -> python3
# 选中的解释器必须能 import flask 和 PIL，否则直接报错。
# 临时换端口：SPLITEMATE_PORT=8011 ./run_server.sh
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
  echo "已尝试：\$SPLITEMATE_PYTHON、$ROOT/.venv、python3" >&2
  echo >&2
  echo "建议建一次软链（之后就不用管了）：" >&2
  echo "  ln -s /path/to/your/venv $ROOT/.venv" >&2
  exit 1
fi

echo "使用解释器：$PYTHON"
exec "$PYTHON" "$ROOT/server/api_app.py" "$@"

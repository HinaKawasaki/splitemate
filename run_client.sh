#!/usr/bin/env bash
# 启动 SplitMate 客户端（Flet 桌面版）
#
# 解释器解析顺序（不做 ~/venvs/* 猜测——你机器上有多个装了 flet 的 venv，
# 猜错了会报"缺 requests"这种很难查的错）：
#   1. $SPLITEMATE_PYTHON
#   2. $ROOT/.venv/bin/python     （推荐：ln -s /path/to/venv .venv）
#   3. python3
# 选中的解释器必须同时能 import flet 和 requests，否则直接报错。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ARCHIVE="$ROOT/vendor/flet-linux-ubuntu24.04-light-amd64.tar.gz"
NEED="flet requests"

# 首次启动时 Flet 会去 GitHub 下载桌面运行时（约 19MB），国内可能只有十几 KB/s。
# vendor/ 里已放好一份，让 Flet 直接用本地文件；解包后缓存到 ~/.flet。
if [ -f "$ARCHIVE" ]; then
  export FLET_CLIENT_URL="file://$ARCHIVE"
fi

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
  echo "或显式指定：" >&2
  echo "  SPLITEMATE_PYTHON=/path/to/venv/bin/python $0" >&2
  exit 1
fi

echo "使用解释器：$PYTHON"
exec "$PYTHON" "$ROOT/client/main.py" "$@"

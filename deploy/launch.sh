#!/usr/bin/env bash
# SplitMate 的 systemd 入口：按实例名启动对应进程，由 splitemate@.service 调用。
#
#   deploy/launch.sh api   → server/api_app.py（纯 API，默认 :8010）
#   deploy/launch.sh web   → client/main.py   （Flet 网页版，默认 :8550）
#   pages 角色仅作历史回退保留，默认安装不再创建该服务。
#
# 也可以单独跑（等价的极简版 run_server.sh / run_client_web.sh）：
#   SPLITEMATE_WEB=1 SPLITEMATE_API=http://192.168.1.10:8010 deploy/launch.sh web
#
# 端口、监听地址、后端地址一律走环境变量，由 ~/.config/splitemate/%i.env 提供。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

PYTHON="$ROOT/.venv/bin/python"
if [ ! -x "$PYTHON" ]; then
  PYTHON="$(command -v python3 || true)"
fi
if [ -z "$PYTHON" ]; then
  echo "[launch] 找不到 Python：先建好 .venv，或装 python3" >&2
  exit 1
fi

case "${1:-}" in
  api)
    exec "$PYTHON" "$ROOT/server/api_app.py"
    ;;
  pages)
    exec "$PYTHON" "$ROOT/server/web_app.py"
    ;;
  web)
    exec "$PYTHON" "$ROOT/client/main.py"
    ;;
  *)
    echo "用法：$0 api|pages|web（收到：${1:-空}）" >&2
    exit 2
    ;;
esac

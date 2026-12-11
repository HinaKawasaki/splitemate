#!/usr/bin/env bash
# 启动「手机可访问」的网页版客户端。
#
# 与 run_client.sh 的区别：
#   * 强制浏览器模式，监听 0.0.0.0（局域网内的手机能连）
#   * 自动把 API 地址指向本机局域网 IP（否则手机上 127.0.0.1 指的是手机自己）
#
# 用法：
#   ./run_client_web.sh
#   SPLITEMATE_LAN_IP=192.168.1.20 ./run_client_web.sh    # 手动指定地址
#
# 注意：手机必须和这台机器在同一个局域网。网页本身没有身份验证，
# 只适合可信的内网环境。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ARCHIVE="$ROOT/vendor/flet-linux-ubuntu24.04-light-amd64.tar.gz"

# 局域网 IP：优先环境变量，其次自动探测
LAN_IP="${SPLITEMATE_LAN_IP:-}"
if [ -z "$LAN_IP" ]; then
  LAN_IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
fi
if [ -z "$LAN_IP" ]; then
  echo "无法自动识别局域网 IP，请手动指定：" >&2
  echo "  SPLITEMATE_LAN_IP=192.168.x.x $0" >&2
  exit 1
fi

API_PORT="${SPLITEMATE_PORT:-8010}"
WEB_PORT="${SPLITEMATE_WEB_PORT:-8550}"

export SPLITEMATE_API="${SPLITEMATE_API:-http://$LAN_IP:$API_PORT}"
export SPLITEMATE_WEB=1
export SPLITEMATE_WEB_HOST="${SPLITEMATE_WEB_HOST:-0.0.0.0}"
export SPLITEMATE_WEB_PORT="$WEB_PORT"

if [ -f "$ARCHIVE" ]; then
  export FLET_CLIENT_URL="file://$ARCHIVE"
fi

# 找一个同时能 import flet 和 requests 的解释器
NEED="flet requests"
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
  echo "找不到同时装了 flet 和 requests 的 Python。" >&2
  echo "建议：ln -s /path/to/your/venv $ROOT/.venv" >&2
  exit 1
fi

echo "──────────────────────────────────────────────"
echo " 手机浏览器打开：http://$LAN_IP:$WEB_PORT"
echo " 接口地址：$SPLITEMATE_API"
echo " 服务端需监听 0.0.0.0（否则手机连不上）："
echo "   SPLITEMATE_HOST=0.0.0.0 ./run_server.sh"
echo
echo " 页面提示「后端未连接」时：点右上角红色胶囊，手填地址"
echo " 或点「扫描局域网」自动找，选一个正确的即可（按会话记住）。"
echo " 也可以直接带参数打开：http://$LAN_IP:$WEB_PORT/?api=$SPLITEMATE_API"
echo "──────────────────────────────────────────────"

exec "$PYTHON" "$ROOT/client/main.py" "$@"

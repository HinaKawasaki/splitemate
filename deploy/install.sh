#!/usr/bin/env bash
# 把 SplitMate 装成 systemd 用户服务（不需要 sudo）。
#
#   deploy/install.sh --api-url http://192.168.1.10:8010
#   deploy/install.sh --api-url http://192.168.1.10:8010 --web-port 8550
#   deploy/install.sh --no-start          # 只装不启动
#
# 做的事：
#   1. 生成 ~/.config/splitemate/{api,web}.env（已存在则保留，不覆盖）
#   2. 用真实路径替换模板占位符，装到 ~/.config/systemd/user/splitemate@.service
#   3. 加 drop-in，让 splitemate@web 等 splitemate@api 起来
#   4. 打开 linger（开机自启、退出登录不停）
#   5. daemon-reload + enable + restart
#
# 第一次装且没给 --api-url 时直接报错：那个地址若写成 127.0.0.1，
# 手机上标签图片会是一片空白，宁可在装的时候拦住。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CONFIG_HOME="${XDG_CONFIG_HOME:-$HOME/.config}"
ENV_DIR="$CONFIG_HOME/splitemate"
UNIT_DIR="$CONFIG_HOME/systemd/user"
UNIT="$UNIT_DIR/splitemate@.service"

API_URL=""
WEB_PORT="8550"
START=1

usage() {
  cat <<'EOF'
用法：deploy/install.sh [--api-url URL] [--web-port 端口] [--no-start]

  --api-url URL   浏览器也能访问的后端地址，例如 http://192.168.1.10:8010
                  第一次安装必须给（或事先写好 ~/.config/splitemate/web.env）
  --web-port      网页版端口，默认 8550
  --no-start      只安装、不开机启动
  -h, --help      显示这段说明
EOF
}

while [ $# -gt 0 ]; do
  case "$1" in
    --api-url)
      API_URL="${2:?--api-url 后面要跟地址}"
      shift 2
      ;;
    --web-port)
      WEB_PORT="${2:?--web-port 后面要跟端口}"
      shift 2
      ;;
    --no-start)
      START=0
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "未知参数：$1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

if [ ! -x "$ROOT/.venv/bin/python" ]; then
  echo "提示：$ROOT/.venv/bin/python 不存在，launch.sh 会退回系统 python3" >&2
fi

mkdir -p "$ENV_DIR" "$UNIT_DIR" "$UNIT_DIR/splitemate@web.service.d"

# ---- 1. 环境变量 ----------------------------------------------------------
if [ -f "$ENV_DIR/api.env" ]; then
  echo "保留 $ENV_DIR/api.env"
else
  cp "$ROOT/deploy/env/api.env.example" "$ENV_DIR/api.env"
  echo "生成 $ENV_DIR/api.env"
fi

if [ -f "$ENV_DIR/web.env" ]; then
  echo "保留 $ENV_DIR/web.env（换后端地址就改它，再 restart）"
else
  if [ -z "$API_URL" ]; then
    echo "缺少 --api-url：网页客户端需要知道「浏览器也能访问」的后端地址。" >&2
    echo "  例：$0 --api-url http://192.168.1.10:8010" >&2
    echo "  别写 127.0.0.1——手机上标签图片会加载不出来。" >&2
    exit 1
  fi
  escaped=$(printf '%s' "$API_URL" | sed 's/[&|]/\\&/g')
  sed -e "s|^SPLITEMATE_API=.*|SPLITEMATE_API=${escaped}|" \
      -e "s|^SPLITEMATE_WEB_PORT=.*|SPLITEMATE_WEB_PORT=${WEB_PORT}|" \
      "$ROOT/deploy/env/web.env.example" > "$ENV_DIR/web.env"
  echo "生成 $ENV_DIR/web.env（后端 ${API_URL}，网页端口 ${WEB_PORT}）"
fi

chmod 600 "$ENV_DIR"/*.env

# ---- 2. 单元文件 ----------------------------------------------------------
tmp="$UNIT.tmp.$$"
sed -e "s|__APP_DIR__|${ROOT}|g" -e "s|__ENV_DIR__|${ENV_DIR}|g" \
  "$ROOT/deploy/splitemate@.service" > "$tmp"
mv "$tmp" "$UNIT"
chmod 644 "$UNIT"
echo "安装 $UNIT"

# ---- 3. web 等 api --------------------------------------------------------
cat > "$UNIT_DIR/splitemate@web.service.d/after-api.conf" <<'EOF'
[Unit]
# 网页客户端一起来就要连 :8010，让 api 先就位
Wants=splitemate@api.service
After=splitemate@api.service
EOF

# ---- 4. linger（用户级服务开机自启的前提）--------------------------------
if [ "$(loginctl show-user "$USER" -p Linger --value 2>/dev/null || true)" = "yes" ]; then
  echo "linger：已开启"
elif loginctl enable-linger "$USER" 2>/dev/null; then
  echo "linger：已开启（开机自启、退出登录不停）"
else
  echo "警告：没能开启 linger——退出登录后服务会被停掉，开机也不会自启。" >&2
  echo "      有 root 的话执行：sudo loginctl enable-linger $USER" >&2
fi

# ---- 5. 端口预检（别跟旧 nohup 进程抢）------------------------------------
api_port=$(sed -n 's/^SPLITEMATE_PORT=//p' "$ENV_DIR/api.env" | tail -1)
web_port=$(sed -n 's/^SPLITEMATE_WEB_PORT=//p' "$ENV_DIR/web.env" | tail -1)
api_port=${api_port:-8010}
web_port=${web_port:-8550}

port_listening() {
  ss -ltnH "sport = :$1" 2>/dev/null | grep -q .
}

busy=0
for pair in "api:$api_port" "web:$web_port"; do
  svc=${pair%%:*}
  port=${pair##*:}
  if ! systemctl --user is-active --quiet "splitemate@$svc.service" && port_listening "$port"; then
    echo "端口 $port 被别的进程占着，splitemate@$svc 起不来。" >&2
    echo "  多半是之前 nohup 跑的旧进程：pkill -f 'client/main.py'、pkill -f 'server/app.py'" >&2
    busy=1
  fi
done
[ "$busy" -eq 0 ] || exit 1

# ---- 6. 生效 --------------------------------------------------------------
systemctl --user daemon-reload

if [ "$START" -eq 1 ]; then
  systemctl --user enable --quiet splitemate@api.service splitemate@web.service
  # 用 restart 而不是 start：升级时旧进程可能还在跑
  systemctl --user restart splitemate@api.service
  systemctl --user restart splitemate@web.service
  sleep 2
  echo
  systemctl --user --no-pager --lines=0 status splitemate@api.service splitemate@web.service || true
  echo
  echo "网页版：http://<本机局域网 IP>:$web_port/"
  echo "API：   http://<本机局域网 IP>:$api_port/api/"
  echo "日志：  journalctl --user -u splitemate@web -f"
else
  echo
  echo "已安装，未启动。启动：systemctl --user enable --now splitemate@api splitemate@web"
fi

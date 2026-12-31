# 用 systemd 托管（可选）

实验室里那台一直开着的机器，建议用 systemd 用户服务托管两个进程（纯 API、
Flet 主界面），替代
`nohup ./run_server.sh &`：

- 崩了自动拉起（`Restart=always`，3 秒后重试，1 分钟内最多 10 次）；
- 开机自启，退出登录也不停（靠 `loginctl enable-linger`）；
- 日志统一进 journald，不用再翻 `nohup.out`。

> 为什么是**用户级**服务：`deploy` 这类部署账号通常没有免密 sudo。
> 用户级单元不需要 root，只要给这个用户开 linger 就能开机自启。

## 一次性准备

```bash
cd ~/splitemate
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt   # 或已有 .venv
```

`config.toml` 里 `server.host` 建议 `0.0.0.0`（手机要访问），`db.path` 用默认即可。

## 安装

```bash
deploy/install.sh --api-url http://192.168.1.10:8010
```

- `--api-url` 是**浏览器也能访问**的后端地址（不是 127.0.0.1）。
  它同时决定手机取标签图的地址，写错就会出现「标签预览空白」。
- `--web-port` 默认 8550，可改。
- `--no-start` 只安装不启动。

装完会启两个实例：

| 实例 | 进程 | 默认端口 | 环境变量 |
|---|---|---|---|
| `splitemate@api` | `server/api_app.py`（纯 `/api`） | 8010 | `~/.config/splitemate/api.env` |
| `splitemate@web` | `client/main.py` | 8550 | `~/.config/splitemate/web.env` |

## 日常运维

```bash
systemctl --user status splitemate@api splitemate@web   # 状态
systemctl --user restart splitemate@web                 # 改完代码/环境变量
journalctl --user -u splitemate@web -f                  # 跟日志
journalctl --user -u splitemate@api -n 100              # 最近 100 行
systemctl --user disable --now splitemate@web           # 停掉并取消自启
```

改后端地址或端口：编辑 `~/.config/splitemate/web.env`，再
`systemctl --user restart splitemate@web`。
（改了 `config.toml` 不用重启 api，服务端按 mtime 热重载。）

## 排障

| 现象 | 原因 | 处理 |
|---|---|---|
| `status` 显示 `activating (auto-restart)` 一直循环 | 端口被旧进程占着 / 启动即崩 | `journalctl --user -u splitemate@web -n 50` 看报错；`pkill -f client/main.py` 清理旧进程后 `systemctl --user restart splitemate@web` |
| 重启机器后服务没起来 | 没开 linger | `loginctl show-user $USER -p Linger` 应为 `yes`；不是就 `sudo loginctl enable-linger $USER` |
| 网页能开、手机能开，但标签图空白 | `web.env` 里 `SPLITEMATE_API` 是 127.0.0.1 或错误网卡 IP | 改成手机能访问的局域网 IP，重启 `splitemate@web` |

> 多网卡机器注意：`hostname -I` 的第一个地址不一定是手机能访问的那个
> （腾讯云机器会先给内网 `10.x`）。`--api-url` 请显式指定。

## 卸载

```bash
systemctl --user disable --now splitemate@web splitemate@api
rm -f ~/.config/systemd/user/splitemate@.service
rm -rf ~/.config/systemd/user/splitemate@web.service.d
systemctl --user daemon-reload
```

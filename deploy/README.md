# 使用 systemd 托管（可选）

对于长期运行的机器，建议使用 systemd 用户服务托管两个进程（API 与 Flet 主界面），
替代 `nohup ./run_server.sh &`：

- 异常退出后自动重启（`Restart=always`，3 秒后重试，1 分钟内最多 10 次）；
- 开机自启，退出登录后服务继续运行（通过 `loginctl enable-linger`）；
- 日志统一写入 journald，无需查看 `nohup.out`。

> **采用用户级服务的原因**：`deploy` 这类部署账号通常没有免密 sudo。
> 用户级单元无需 root，只需为该用户启用 linger 即可开机自启。

## 一次性准备

```bash
cd ~/splitemate
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt   # 或已有 .venv
```

`config.toml` 中 `server.host` 建议设为 `0.0.0.0`（以便移动端访问），`db.path` 保持默认即可。

## 安装

```bash
deploy/install.sh --api-url http://192.168.1.10:8010
```

- `--api-url` 是**浏览器可访问**的后端地址（不能为 127.0.0.1）。
  该地址同时用于移动端获取标签图片；配置错误将导致「标签预览空白」。
- `--web-port` 默认为 8550，可修改。
- `--no-start` 仅安装，不启动服务。

安装完成后启动两个实例：

| 实例 | 进程 | 默认端口 | 环境变量 |
|---|---|---|---|
| `splitemate@api` | `server/api_app.py`（纯 `/api`） | 8010 | `~/.config/splitemate/api.env` |
| `splitemate@web` | `client/main.py` | 8550 | `~/.config/splitemate/web.env` |

## 运维

```bash
systemctl --user status splitemate@api splitemate@web   # 状态
systemctl --user restart splitemate@web                 # 修改代码或环境变量后
journalctl --user -u splitemate@web -f                  # 跟踪日志
journalctl --user -u splitemate@api -n 100              # 最近 100 行
systemctl --user disable --now splitemate@web           # 停止并取消自启
```

修改后端地址或端口：编辑 `~/.config/splitemate/web.env`，然后执行
`systemctl --user restart splitemate@web`。
（修改 `config.toml` 后无需重启 API 服务，服务端会依据文件 mtime 热重载。）

## 排障

| 现象 | 原因 | 处理 |
|---|---|---|
| `status` 显示 `activating (auto-restart)` 且持续循环 | 端口被旧进程占用／启动即退出 | 通过 `journalctl --user -u splitemate@web -n 50` 查看错误；执行 `pkill -f client/main.py` 清理旧进程后运行 `systemctl --user restart splitemate@web` |
| 重启机器后服务未启动 | 未启用 linger | `loginctl show-user $USER -p Linger` 应为 `yes`；否则执行 `sudo loginctl enable-linger $USER` |
| 页面可访问但标签图片空白 | `web.env` 中 `SPLITEMATE_API` 为 127.0.0.1 或错误的网卡 IP | 改为移动端可访问的局域网 IP，并重启 `splitemate@web` |

> **多网卡环境说明**：`hostname -I` 返回的第一个地址不一定是移动端可访问的地址
> （例如腾讯云主机可能优先返回内网 `10.x`）。请显式指定 `--api-url`。

## 卸载

```bash
systemctl --user disable --now splitemate@web splitemate@api
rm -f ~/.config/systemd/user/splitemate@.service
rm -rf ~/.config/systemd/user/splitemate@web.service.d
systemctl --user daemon-reload
```

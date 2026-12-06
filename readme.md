# SplitMate

Cell passage calculator and label printer for wet labs — from counting cells to a printed label, without the mental arithmetic.

细胞传代的小工具：把「计数 → 判断数据可不可信 → 算传代配方 → 打标签」这条流水线自动化，
省下反复按计算器的时间。

## 它做什么

1. 输入几次细胞计数（×10⁶ cells/mL）
2. 判定这组数据能不能用（相对偏差 RD / 变异系数 CV，阈值可配）
3. 按工艺表取当天目标接种密度 C2，算出：
   - **V1**：需要取用的原液体积（C1·V1 = C2·V2）
   - **培养基**：需要补加的新鲜培养基体积
4. 生成 20×10 mm、300 dpi 的单色 BMP 标签并记录批次

## 特性

- **可靠度校验**：n=1 只警告、n=2 看 RD、n≥3 同时看 RD 与 CV，未通过时可选择强制记录
- **工艺参数可追溯**：接种密度、QC 阈值存在数据库里，带 `effective_from`，能回答「那天的 C2 是多少」
- **设备参数与工艺参数分离**：打印机 DPI／标签尺寸／字体在 `config.toml`，工艺在 `/settings` 页面
- **标签自动适配**：批次号过长时自动缩小字号，不会被裁掉
- **批次谱系**：动作与批次用「动作 + 边」模型记录，SPLIT／MERGE 同一套结构（目前只有传代在用）

## 快速开始

```bash
pip install -r requirements.txt

./run_server.sh          # 服务端，默认 http://127.0.0.1:8010
./run_client.sh          # 另一个终端，启动客户端
```

首次启动后打开 **http://127.0.0.1:8010/settings** 填写本实验室的工艺参数——
数据库里初始写入的是**示例值**，不改会算错。

### 指定 Python 解释器

启动脚本按 `$SPLITEMATE_PYTHON` → `./.venv/bin/python` → `python3` 的顺序找解释器，
并校验依赖是否齐全。推荐建一次软链：

```bash
ln -s /path/to/your/venv .venv
```

### 客户端首次启动会下载运行时

`pip install flet` 只装 Python 侧，Flet 桌面运行时（约 19 MB）默认在首次启动时从
GitHub Releases 下载，国内网络可能只有十几 KB/s。如果下载太慢，可以把那个 tar.gz
放到 `vendor/` 下，`run_client.sh` 会优先用本地文件（解包后缓存在 `~/.flet`）。

没有图形界面时客户端会自动切到浏览器模式，默认 `http://127.0.0.1:8550`。

## 遇到问题

先看 [docs/使用注意事项.md](docs/使用注意事项.md)：端口占用、手机连不上、
网页卡启动画面、中文方块、标签预览空白等问题都有对应处理。

## 界面语言

默认中文。顶栏按钮可随时切换中/英；也可以启动时指定英文（中文字体出问题时的兜底）：

```bash
SPLITEMATE_LANG=en ./run_client.sh
```

## 手机访问（推荐先试这个）

不用装 APK，浏览器就能用：

```bash
# 1. 服务端监听所有网卡
SPLITEMATE_HOST=0.0.0.0 ./run_server.sh

# 2. 另开终端，起网页版客户端
./run_client_web.sh
```

会打印 `手机浏览器打开：http://192.168.x.x:8550`。手机连同一个 WiFi 直接访问，
在浏览器菜单里选「添加到主屏幕」，用起来和 App 差不多。

> 网页版没有身份验证，只适合可信的内网环境。

## 打包 APK（可选）

不需要 Android Studio，但需要 Flutter SDK + Android SDK 命令行工具（约 2–3 GB）：

1. 装 Flutter SDK
2. `sdkmanager --licenses` 接受许可，安装 `platform-tools`、`platforms;android-34`、`build-tools`
3. `flet build apk`

两个注意点：安卓 9+ 默认禁止明文 HTTP（需在打包配置里允许 cleartext）；
服务端必须监听 `0.0.0.0`。

## 配置

| 内容 | 位置 | 谁改 |
|---|---|---|
| 打印机 DPI、标签尺寸、字体、输出目录、数据库路径 | `config.toml` | 管理员（改完自动重载） |
| 接种密度（按星期）、QC 阈值、批次编号模板 | `/settings` 页面，或 `POST /api/config` | 实验员 |

## HTTP 接口

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/health` | 健康检查 |
| GET/POST | `/api/config` | 读／改工艺参数 |
| GET | `/api/batches`、`/api/batches/<id>` | 批次列表／详情（含谱系与动作流水） |
| POST | `/api/passage/calc` | 只计算，不写库 |
| POST | `/api/passage` | 计算 + 记录 + 生成标签 |
| GET | `/api/label/<name>` | 标签 BMP（`?download=1` 走附件） |
| GET | `/api/preview/<name>` | 标签 PNG（界面预览用） |
| GET/POST | `/settings` | 工艺设置页（手机可用） |

## 测试

```bash
python tests/run_all.py
```

会自动起停服务端、全部使用临时数据库，覆盖核心算法、HTTP 接口与客户端流程。

## 目录

```
config.toml      设备层配置
server/          Flask 服务 + 计算 + SQLite
client/          Flet 客户端
tests/           测试（一键跑）
docs/            设计与说明
run_server.sh    启动服务端
run_client.sh    启动客户端
```

## 许可

MIT。拿去改、拿去用、拿去闭源都行，只保留版权声明。

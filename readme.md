# SplitMate

Cell passage calculator and label printer for wet labs — from counting cells to a printed label, without the mental arithmetic.

细胞传代的小工具：把「计数 → 判断数据可不可信 → 算传代配方 → 打标签」这条流水线自动化，
省下反复按计算器的时间。

> ⚠️ **使用范围**：本项目面向可信实验室局域网，当前**没有身份验证**，
> 请勿直接暴露到公网。它不是经过验证的 GxP/临床系统，安全说明见
> [SECURITY.md](SECURITY.md)。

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
- **配置生效预览**：保存工艺参数后显示下次传代将使用的 C2，以及标签尺寸和 DPI，不用等下一条记录才发现配错
- **未通过计数复核**：Warning / Error 不再直接出标签，而是按「父批次 + 计数日期」暂存到 `/tmp`；累计 3 次后可跨实验统计，按「合并均值 95% 置信区间 + RD/CV」双判据给出结论，可用时记为 `STATISTICAL_REVIEW`，原始尝试随记录一起留档
- **一次传代多瓶**：同一种子批次可在一次分装中产生多瓶，每瓶有自己的条件、目标密度/体积、配方和标签，批次谱系里仍是一个 SPLIT 动作
- **生长实验**：一个实验可包含多个瓶/条件，数周内每天可多次记录密度；Warning/Error 照常保存并标记；曲线数据与绘图接缝见 [docs/growth-experiment.md](docs/growth-experiment.md) 与 [docs/growth-plot-interface.md](docs/growth-plot-interface.md)
- **转染 DNA/PEI 计算与记录**：按 SOP 配置的母液浓度与质量比，算出每孔/总量的 DNA、PEI、稀释液体积，支持损耗余量、双管分液、板型预设、移液下限与预稀释建议、一板多组；计算只算不写，可显式保存为转染记录（`TRANSFECT` 动作、配方快照、可选转染后批次）；记录效率/存活率（重复孔 RD/CV 判定），并生成可打印操作卡与 DNA/PEI 管标签（文档 [docs/transfection-calculator.md](docs/transfection-calculator.md)）
- **转染实验方案**：长表 CSV 批量导入（同一条件多行 = 共转染多质粒）；转染前计数后逐条件决定稀释/浓缩，按每 10⁶ 细胞剂量计算实际 DNA；独立 Web 操作指导表（A4 每页 6 个条件框、自动分页）；导出 CSV/XLSX；执行后可保存为转染记录（文档 [docs/transfection-plan.md](docs/transfection-plan.md)）
- **项目与转染过程追踪**：按项目组织多个不同日期的实验组，未执行时可编辑；项目级 1..N 可变长质粒列表（支持 1 个/3 个以上），宽表总 DNA 按质量比拆分；每管最终复合物；A4 操作表打印批次号与固定 SOP；过程追踪与同一天多次测量；项目级绝对密度容差，计数后按目标密度弹窗给出稀释/浓缩方案、确认日志与复测循环（文档 [docs/cho-project.md](docs/cho-project.md)）
- **基础计数与按路径导入**：Flet 顶层「计数」或 `/counts` 先独立计数并保存均值/RD/CV/判定；再按「模块 / 项目 / 操作」搜索目标，导入常规传代（Flet 直接带出计数）、生长实验某瓶某天、转染项目某条件某阶段（文档 [docs/basic-count.md](docs/basic-count.md)）
- **标签自动适配**：批次号过长时自动缩小字号，不会被裁掉
- **批次谱系**：动作与批次用「动作 + 边」模型记录，SPLIT／MERGE／TRANSFECT 同一套结构（传代与转染记录在用）
- **细胞用途 → 目标密度**：按「对数期范围 / 期望密度 / 间隔」规划 C2；页面与接口已就绪，算法待接入（接口文档 [docs/density-api.md](docs/density-api.md)，设计说明 [docs/density-module.md](docs/density-module.md)）

## 快速开始

```bash
pip install -r requirements.txt

./run_server.sh          # 纯 API，默认 http://127.0.0.1:8010
./run_client.sh          # 另一个终端，启动客户端
```

8010 只提供 `/api`；项目、基础计数、方案列表/详情/计数/密度/过程追踪、
保存转染记录/导出/重新导入/CSV 文件选择/A4 打印、设置已在 Flet 8550；
页面服务 8551 已停用（代码仅作历史回退与测试）。
`GET /api` 返回英文索引与端点列表；外部 API 错误默认英文
（Flet 客户端带 `X-SplitMate-Client: flet` 保留中文详情）。
首次启动后在 Flet 顶部「⚙ 设置」填写本实验室的工艺参数——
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

### 部署到长期开着的机器（systemd）

`run_server.sh` / `run_client_web.sh` 适合临时跑；要开机自启、崩了自动拉起，
用项目自带的 systemd 用户服务模板，不需要 root：

```bash
deploy/install.sh --api-url http://192.168.1.10:8010   # 手机能访问的后端地址
```

会装成 `splitemate@api`（8010，纯 API）和 `splitemate@web`（8550，Flet）
两个实例，
日志进 journald。细节、运维命令和排障见 [deploy/README.md](deploy/README.md)。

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

界面会跟着窗口宽度走：窄屏（手机）把左侧栏折成顶部一行按钮，「结果」和「标签预览」
上下堆叠、输入框收缩到屏宽；谱系图比屏幕宽时可以左右滑动。横竖屏切换或拉宽窗口
会自动重排，不用刷新。

### 找不到后端？自己指定

网页版的 Python 跑在服务端，所以「连哪个后端」是服务端视角决定的；多网卡机器、
反向代理、换端口都可能让自动探测失效。这时**顶栏的胶囊会变红**
（`● 后端未连接 · 点击设置`），内容区顶部也会出现一条红色横条，点它们打开
「后端连接」对话框，可以：

- 手填服务端地址（裸 IP 会自动补成 `http://<ip>:8010`）
- **扫描局域网**，从探测到的后端里点「用这个」直接切换
- 单独填「浏览器地址」（手机访问时标签图片要用局域网 IP）
- 地址按浏览器会话记住，也可以直接带参数打开：`?api=http://192.168.1.5:8010`

细节见 [docs/使用注意事项.md](docs/使用注意事项.md#提示后端未连接--扫描不到后端)。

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
| 接种密度（按星期）、QC 阈值、统计复核 CI 半宽、批次编号模板 | `/settings` 页面，或 `POST /api/config` | 实验员 |

## HTTP 接口

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/health` | 健康检查 |
| GET/POST | `/api/config` | 读／改工艺参数（响应含生效预览 `preview`） |
| GET | `/api/batches`、`/api/batches/<id>` | 批次列表／详情（含谱系与动作流水） |
| POST | `/api/passage/calc` | 只计算，不写库；带 `bottles` 时按瓶返回配方 |
| POST | `/api/passage` | 计算 + 记录 + 生成标签；Warning/Error 自动暂存待复核，`review_session_key` 写统计复核记录，`bottles` 为多瓶分装 |
| GET | `/api/pending` | 列出 `/tmp` 中暂存的未通过尝试 |
| POST | `/api/pending/analyze` | 合并同一会话并计算统计复核（只算不写） |
| GET/POST | `/api/growth/experiments` | 生长实验列表／新建 |
| GET | `/api/growth/experiments/<id>` | 生长实验详情（瓶、测量、绘图是否可用） |
| POST | `/api/growth/experiments/<id>/arms` | 往实验里加瓶（批次 + 条件） |
| POST | `/api/growth/experiments/<id>/measurements` | 记录一次测量（可一次写多瓶、可同日多次） |
| GET | `/api/growth/experiments/<id>/series` | 生长曲线数据（可过滤 Warning/Error） |
| GET | `/api/growth/experiments/<id>/plot.png` | 生长曲线 PNG（绘图接口未接入时 501） |
| POST | `/api/density/plan` | 细胞用途 → 目标密度（算法未接入时返回 501） |
| GET | `/api/transfection/defaults` | 转染 SOP 默认值与板型预设（只读） |
| POST | `/api/transfection/calc` | 只算转染用量（不写库；支持预设、双管分液、一板多组） |
| POST/GET | `/api/transfection/runs` | 保存转染记录 / 列表（`TRANSFECT` 动作 + 配方快照 + 可选输出批次） |
| GET | `/api/transfection/runs/<id>` | 单条转染记录详情（含每组配方快照） |
| POST/GET | `/api/transfection/runs/<id>/measurements` | 记录 / 查看转染效率与存活率（可带重复孔与 RD/CV 判定） |
| GET | `/api/transfection/runs/<id>/card` | 可打印的转染操作卡（HTML） |
| GET | `/api/transfection/runs/<id>/labels/<group>/<dna\|pei>` | DNA/PEI 管标签（BMP，`?download=1` 走附件） |
| GET | `/transfection/plans` | 转染实验方案页面（批量导入表单） |
| GET | `/transfection/plans/<id>` | 方案详情（计数更新、稀释/浓缩、保存为转染记录） |
| GET | `/transfection/plans/<id>/sheet` | A4 操作指导表（每页 6 个条件框） |
| GET/POST | `/projects/new` | 新建项目（1–3 组批次/日期/代次/培养基/摇床 + 宽表设计） |
| GET | `/projects`、`/projects/<id>` | 项目列表 / 项目详情与生成各组方案 |
| GET/POST | `/projects/<id>/edit` | 编辑未执行项目并重算组方案 |
| POST | `/projects/<id>/groups/<gid>/plan` | 为第 N 组生成方案 |
| GET/POST | `/transfection/plans/<id>/process` | 转染过程追踪（D1/D3-5/收获/表达量/纯度） |
| GET/POST | `/transfection/plans/<id>/measurements` | 同条件/阶段/日期多次测量 |
| GET/POST | `/counts`、`/counts/<id>` | 基础计数列表 / 结果与目标搜索 |
| POST | `/counts/<id>/import-growth`、`import-process` | 导入生长测量 / 转染过程测量 |
| GET | `/api/basic-counts/<id>` | 客户端带出基础计数 |
| GET/POST | `/api/basic-counts` | Flet 计数列表/新增 |
| GET | `/api/basic-counts/<id>/targets` | Flet 目标搜索 |
| POST | `/api/basic-counts/<id>/import-growth`、`.../import-process` | Flet 导入生长/过程 |
| GET/POST | `/api/transfection/plans` | 方案列表 / JSON 创建（`csv_text`） |
| GET/PATCH | `/api/transfection/plans/<id>` | 方案详情 / 更新计数或条件 |
| POST | `/api/transfection/plans/<id>/run` | 方案保存为转染记录 |
| GET | `/api/transfection/plans/import-template.csv` | 长表 CSV 导入模板 |
| GET | `/api/transfection/plans/<id>/export.csv`、`export.xlsx` | 导出方案元数据与明细 |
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
deploy/          systemd 模板与安装脚本（长期运行用）
run_server.sh    启动服务端
run_client.sh    启动客户端
```

## 许可

MIT。拿去改、拿去用、拿去闭源都行，只保留版权声明。

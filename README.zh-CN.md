# SplitMate

[![tests](https://github.com/HinaKawasaki/splitemate/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/HinaKawasaki/splitemate/actions/workflows/tests.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Release](https://img.shields.io/github/v/release/HinaKawasaki/splitemate)](https://github.com/HinaKawasaki/splitemate/releases)

**简体中文** | [English](README.md)

SplitMate 是面向细胞培养实验室的传代计算与标签打印工具，覆盖细胞计数、数据可靠性判定、
传代配方计算、标签生成与批次记录等流程。

> **适用范围与安全提示**
>
> 本项目面向可信实验室局域网环境，当前版本不提供身份验证，请勿直接暴露至公网。
> 本项目不是经过验证的 GxP/临床系统，不提供数据完整性或法规合规保证。
> 详见 [SECURITY.md](SECURITY.md)。

## 核心流程

1. 输入多次细胞计数（×10⁶ cells/mL）。
2. 判定计数数据的可靠性（相对偏差 RD / 变异系数 CV，阈值可配置）。
3. 根据工艺参数中当日生效的目标接种密度 C2 计算：
   - **V1**：需取用的原液体积（C1·V1 = C2·V2）
   - **培养基**：需补加的新鲜培养基体积
4. 生成 20×10 mm、300 dpi 的单色 BMP 标签并记录批次。

## 主要功能

- **计数可靠性判定**：按样本量采用分级判定规则（n=1 仅告警；n=2 依据 RD；n≥3 同时依据 RD 与 CV），
  未通过时可选择强制记录。
- **工艺参数版本化**：接种密度、QC 阈值等工艺参数存储于数据库，并按 `effective_from` 管理生效日期，
  可追溯任意日期所采用的 C2 及判定阈值。
- **配置分层**：设备参数（打印机 DPI、标签尺寸、字体）位于 `config.toml`；
  工艺参数通过 `/settings` 页面管理。
- **配置生效预览**：保存工艺参数后即时显示下次传代所使用的 C2、标签尺寸与 DPI，便于在记录前核对配置。
- **未通过计数复核**：判定为 Warning / Error 的计数不直接生成标签，而是按「父批次 + 计数日期」暂存至 `/tmp`；
  同一会话累计 3 次后可进行跨实验统计，依据合并均值 95% 置信区间与 RD/CV 双判据给出结论，
  通过时记为 `STATISTICAL_REVIEW`，并保留原始尝试记录。
- **一次传代多瓶**：一次分装可由同一种子批次产生多个子批次，各子批次具有独立条件、目标密度/体积、
  配方与标签；在批次谱系中仍记录为一个 SPLIT 动作。
- **生长实验**：一个实验可包含多个瓶/条件，支持在数周周期内每日多次记录密度；Warning/Error 测量照常保存并标记；
  曲线数据与绘图接口见 [docs/growth-experiment.md](docs/growth-experiment.md) 与
  [docs/growth-plot-interface.md](docs/growth-plot-interface.md)。
- **转染 DNA/PEI 计算与记录**：按 SOP 配置的母液浓度与质量比，计算每孔及总量的 DNA、PEI 与稀释液体积，
  支持损耗余量、双管分液、板型预设、移液下限与预稀释建议、一板多组；计算与保存分离，
  可显式保存为转染记录（`TRANSFECT` 动作、配方快照、可选转染后批次）；支持记录效率/存活率
  （重复孔 RD/CV 判定），并生成可打印操作卡与 DNA/PEI 管标签
  （文档 [docs/transfection-calculator.md](docs/transfection-calculator.md)）。
- **转染实验方案**：支持长表 CSV 批量导入（同一条件多行表示共转染多个质粒）；转染前计数后逐条件计算稀释/浓缩，
  并按每 10⁶ 细胞剂量计算实际 DNA；提供独立 Web 操作指导表（A4 每页 6 个条件框、自动分页）；
  支持 CSV/XLSX 导出及执行后保存为转染记录
  （文档 [docs/transfection-plan.md](docs/transfection-plan.md)）。
- **项目与转染过程追踪**：按项目组织多个不同日期的实验组，未执行时可编辑；支持项目级 1..N 可变长质粒列表
  （1 个、3 个及以上），宽表总 DNA 按质量比拆分；支持每管最终复合物体积、A4 操作表打印批次号与固定 SOP、
  过程追踪及同日多次测量；项目级绝对密度容差，计数后按目标密度提供稀释/浓缩方案、确认日志与复测循环
  （文档 [docs/cho-project.md](docs/cho-project.md)）。
- **基础计数与按路径导入**：支持通过 Flet「计数」或 `/counts` 先独立计数并保存均值、RD、CV 与判定结果；
  其后按「模块 / 项目 / 操作」检索目标，将计数导入常规传代（Flet 可自动带出）、生长实验的指定瓶与日期，
  或转染项目的指定条件与阶段（文档 [docs/basic-count.md](docs/basic-count.md)）。
- **标签自动适配**：批次号过长时自动缩小字号，避免裁切。
- **批次谱系**：动作与批次采用「动作 + 边」模型记录，SPLIT、MERGE、TRANSFECT 共用同一数据结构
  （当前用于传代与转染记录）。点击节点会切换当前操作批次并显示它的传代记录；顶部状态按钮作用于
  选中的批次。
- **传代提醒**：按工艺表中配置了 C2 的星期推算传代日，当天到期的 ACTIVE 批次会显示在谱系图旁，
  可直接用 X 标记为已用尽／已遗弃／污染／死亡／已冻存，或用 V 跳到传代页并以该批次作为父批次
  自动带出细胞系与代次。
- **细胞用途与目标密度规划**：支持依据对数期范围、期望密度与传代间隔规划 C2；页面与接口已提供，
  算法尚待接入（接口文档 [docs/density-api.md](docs/density-api.md)，设计说明
  [docs/density-module.md](docs/density-module.md)）。

## 快速开始

```bash
pip install -r requirements.txt

./run_server.sh          # 仅提供 API，默认 http://127.0.0.1:8010
./run_client.sh          # 另开终端，启动客户端
```

服务端默认监听 `8010`，仅提供 `/api`。主要界面由 Flet 客户端提供（默认 `http://127.0.0.1:8550`）；
项目、基础计数、转染方案与过程追踪、工艺设置等均位于该客户端。历史页面服务 `8551` 已停用，
相关代码仅保留用于回退与测试。
`GET /api` 返回英文索引与端点列表；外部 API 错误信息默认使用英文
（Flet 客户端通过 `X-SplitMate-Client: flet` 请求头保留中文详情）。
首次启动后，请在 Flet 顶部「设置」中配置本实验室的工艺参数。
数据库初始值为示例数据，未修改将导致计算结果不准确。

### 指定 Python 解释器

启动脚本按 `$SPLITEMATE_PYTHON` → `./.venv/bin/python` → `python3` 的顺序查找解释器，
并校验依赖是否齐全。建议创建软链接：

```bash
ln -s /path/to/your/venv .venv
```

### 客户端运行时下载

`pip install flet` 仅安装 Python 包；Flet 桌面运行时（约 19 MB）默认在首次启动时从
GitHub Releases 下载，国内网络下载速度可能较低。如下载缓慢，可将对应 `tar.gz` 文件置于
`vendor/` 目录，`run_client.sh` 将优先使用本地文件（解包后缓存至 `~/.flet`）。

在无图形界面环境中，客户端会自动切换至浏览器模式，默认地址为 `http://127.0.0.1:8550`。

### 部署到长期运行的机器（systemd）

`run_server.sh` 与 `run_client_web.sh` 适用于临时运行。如需开机自启与异常退出自动重启，
可使用项目提供的 systemd 用户服务模板，无需 root 权限：

```bash
deploy/install.sh --api-url http://192.168.1.10:8010   # 设备可访问的后端地址
```

安装后生成 `splitemate@api`（8010，API）与 `splitemate@web`（8550，Flet）两个服务实例，
日志写入 journald。运维说明与故障排查见 [deploy/README.md](deploy/README.md)。

## 故障排查

请先参阅 [docs/使用注意事项.md](docs/使用注意事项.md)：其中涵盖端口占用、移动端无法连接、
页面停留在启动画面、中文字体显示异常、标签预览空白等问题的处理方法。

## 界面语言

界面默认中文，可通过顶栏控件切换中/英文；也可在启动时指定英文，
作为中文字体渲染异常时的替代方案：

```bash
SPLITEMATE_LANG=en ./run_client.sh
```

## 移动端访问

无需安装 APK，可直接通过浏览器访问：

```bash
# 1. 服务端监听所有网卡
SPLITEMATE_HOST=0.0.0.0 ./run_server.sh

# 2. 另开终端，启动 Web 客户端
./run_client_web.sh
```

启动后终端会输出访问地址，例如 `手机浏览器打开：http://192.168.x.x:8550`。
手机接入同一局域网后即可访问，并可将其添加至主屏幕。

界面布局随窗口宽度自适应：窄屏下左侧栏折叠为顶部导航，「结果」与「标签预览」纵向排列，
输入框适配屏幕宽度；谱系图超出屏幕宽度时支持横向滚动。横竖屏切换或窗口尺寸变化时自动重排，
无需刷新。

### 手动指定后端地址

Web 客户端运行于服务端，其连接的后端地址由服务端视角决定；多网卡、反向代理或非默认端口等情况
可能导致自动探测失败。此时顶栏状态指示显示为 `● 后端未连接 · 点击设置`，内容区顶部同时出现提示条；
点击任一处可打开「后端连接」对话框，支持：

- 手动填写服务端地址（裸 IP 自动补全为 `http://<ip>:8010`）
- 从发现的候选后端中选择并切换
- 单独配置浏览器地址（移动端访问时，标签图片需使用局域网地址）
- 地址按浏览器会话保存，也可通过 `?api=http://192.168.1.5:8010` 直接指定

详情见 [docs/使用注意事项.md](docs/使用注意事项.md#提示后端未连接或无法扫描到后端)。

> Web 客户端未提供身份验证，仅适用于可信内网环境。

## 打包 Android 应用（可选）

无需 Android Studio，但需安装 Flutter SDK 与 Android SDK 命令行工具（约 2–3 GB）：

1. 安装 Flutter SDK
2. 运行 `sdkmanager --licenses` 接受许可，并安装 `platform-tools`、`platforms;android-34`、`build-tools`
3. 运行 `flet build apk`

注意事项：Android 9 及以上默认禁止明文 HTTP 通信，需在打包配置中允许 cleartext；
服务端须监听 `0.0.0.0`。

## 配置

| 内容 | 位置 | 维护方 |
|---|---|---|
| 打印机 DPI、标签尺寸、字体、输出目录、数据库路径 | `config.toml` | 管理员（修改后自动重新加载） |
| 接种密度（按星期）、QC 阈值、统计复核 CI 半宽、批次编号模板 | `/settings` 页面，或 `POST /api/config` | 实验人员 |

## HTTP 接口

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/health` | 健康检查 |
| GET/POST | `/api/config` | 读取／修改工艺参数（响应含生效预览 `preview`） |
| GET | `/api/batches`、`/api/batches/<id>` | 批次列表／详情（含谱系与动作流水） |
| GET | `/api/passages/due` | 当天到期的 ACTIVE 批次（按工艺表中的 C2 星期推算） |
| POST | `/api/passage/calc` | 仅计算，不写入数据库；提供 `bottles` 时按瓶返回配方 |
| POST | `/api/passage` | 计算、记录并生成标签；Warning/Error 自动暂存待复核，`review_session_key` 写入统计复核记录，`bottles` 用于多瓶分装 |
| GET | `/api/pending` | 列出暂存于 `/tmp` 的未通过计数尝试 |
| POST | `/api/pending/analyze` | 合并同一会话并计算统计复核（仅计算，不写入） |
| GET/POST | `/api/growth/experiments` | 生长实验列表／新建 |
| GET | `/api/growth/experiments/<id>` | 生长实验详情（瓶、测量、绘图是否可用） |
| POST | `/api/growth/experiments/<id>/arms` | 向实验添加瓶（批次 + 条件） |
| POST | `/api/growth/experiments/<id>/measurements` | 记录一次测量（可一次写入多瓶，支持同日多次） |
| GET | `/api/growth/experiments/<id>/series` | 生长曲线数据（可过滤 Warning/Error） |
| GET | `/api/growth/experiments/<id>/plot.png` | 生长曲线 PNG（绘图接口未接入时返回 501） |
| POST | `/api/density/plan` | 细胞用途 → 目标密度（算法未接入时返回 501） |
| GET | `/api/transfection/defaults` | 转染 SOP 默认值与板型预设（只读） |
| POST | `/api/transfection/calc` | 仅计算转染用量（不写入数据库；支持预设、双管分液、一板多组） |
| POST/GET | `/api/transfection/runs` | 保存转染记录／列表（`TRANSFECT` 动作 + 配方快照 + 可选输出批次） |
| GET | `/api/transfection/runs/<id>` | 单条转染记录详情（含每组配方快照） |
| POST/GET | `/api/transfection/runs/<id>/measurements` | 记录／查看转染效率与存活率（可带重复孔与 RD/CV 判定） |
| GET | `/api/transfection/runs/<id>/card` | 可打印的转染操作卡（HTML） |
| GET | `/api/transfection/runs/<id>/labels/<group>/<dna\|pei>` | DNA/PEI 管标签（BMP；`?download=1` 以附件形式下载） |
| GET | `/transfection/plans` | 转染实验方案页面（批量导入表单） |
| GET | `/transfection/plans/<id>` | 方案详情（计数更新、稀释/浓缩、保存为转染记录） |
| GET | `/transfection/plans/<id>/sheet` | A4 操作指导表（每页 6 个条件框） |
| GET/POST | `/projects/new` | 新建项目（1–3 组批次/日期/代次/培养基/摇床 + 宽表设计） |
| GET | `/projects`、`/projects/<id>` | 项目列表／项目详情与生成各组方案 |
| GET/POST | `/projects/<id>/edit` | 编辑未执行项目并重新计算组方案 |
| POST | `/projects/<id>/groups/<gid>/plan` | 为第 N 组生成方案 |
| GET/POST | `/transfection/plans/<id>/process` | 转染过程追踪（D1/D3-5/收获/表达量/纯度） |
| GET/POST | `/transfection/plans/<id>/measurements` | 同条件/阶段/日期多次测量 |
| GET/POST | `/counts`、`/counts/<id>` | 基础计数列表／结果与目标搜索 |
| POST | `/counts/<id>/import-growth`、`import-process` | 导入生长测量／转染过程测量 |
| GET | `/api/basic-counts/<id>` | 客户端带出基础计数 |
| GET/POST | `/api/basic-counts` | Flet 计数列表／新增 |
| GET | `/api/basic-counts/<id>/targets` | Flet 目标搜索 |
| POST | `/api/basic-counts/<id>/import-growth`、`.../import-process` | Flet 导入生长／过程测量 |
| GET/POST | `/api/transfection/plans` | 方案列表／JSON 创建（`csv_text`） |
| GET/PATCH | `/api/transfection/plans/<id>` | 方案详情／更新计数或条件 |
| POST | `/api/transfection/plans/<id>/run` | 将方案保存为转染记录 |
| GET | `/api/transfection/plans/import-template.csv` | 长表 CSV 导入模板 |
| GET | `/api/transfection/plans/<id>/export.csv`、`export.xlsx` | 导出方案元数据与明细 |
| GET | `/api/label/<name>` | 标签 BMP（`?download=1` 以附件形式下载） |
| GET | `/api/preview/<name>` | 标签 PNG（界面预览用） |
| GET/POST | `/settings` | 工艺设置页（支持移动端） |

## 测试

```bash
python tests/run_all.py
```

测试会自动启动并停止服务端，全程使用临时数据库，覆盖核心算法、HTTP 接口与客户端流程。

## 目录结构

```
config.toml      设备层配置
server/          Flask 服务、计算逻辑与 SQLite
client/          Flet 客户端
tests/           测试（一键运行）
docs/            设计与说明文档
deploy/          systemd 模板与安装脚本（用于长期运行）
run_server.sh    启动服务端
run_client.sh    启动客户端
```

## 参与贡献

欢迎参与贡献。开发环境配置、测试与提交规范见 [CONTRIBUTING.md](CONTRIBUTING.md)。

## 许可

本项目采用 MIT License。允许复制、修改、再分发及商业使用，但需保留原始版权声明与许可声明。
完整条款见 [LICENSE](LICENSE)。

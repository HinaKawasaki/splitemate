# 生长实验（多瓶传代 + 每日计数 + 生长曲线）

> 状态：实现规格（2026-12-19）。
> 本文是生长实验与「一次传代多瓶」的确定性规格：表结构、接口、页面、
> 校验和验收标准以本文为准；绘图代码由项目所有者用 matplotlib 实现，
> 接口约定见 [growth-plot-interface.md](growth-plot-interface.md)。

## 1. 目标与非目标

### 目标

- 一次传代从一个种子批次分出多瓶（不同培养条件 / 不同初始密度）；
- 每瓶对应一个批次，可在同一实验里连续数周记录多个时间点的计数；
- 计数失败（Warning/Error）也必须保存并标注，绘图时可选择排除；
- 同一实验里可以按瓶、按条件查看生长数据，供生长曲线 / 对比分析使用；
- 不改动现有普通传代、批次谱系和统计复核的既有行为。

### 非目标（本阶段不做）

- 不实现 matplotlib 绘图；只提供数据接口和绘图函数接缝；
- 不做换液、加药、传代事件的日程记录（测量备注可临时记）；
- 不自动拟合倍增时间、迟滞期、最大密度等参数；
- 不在生长测量上套用「3 次失败合并统计」（不同时间点不是同一总体的重复）；
- 不删除任何测量；也不提供「删除到通过」；
- 不自动改变父批次状态（生长实验的瓶仍按普通批次状态管理）。

## 2. 导航

一级：

- **细胞操作**：二级标签「普通传代」「生长实验」「密度规划」
- **批次谱系**
- 顶栏「⚙ 设置」

「转染前传代」等密度/用途模型确定后再作为传代目的或新二级标签加入，本阶段隐藏。

## 3. 一次性传代多瓶（passage_bottle）

普通传代页增加「一次分装多瓶」开关。开关打开后：

- 计数、细胞系、代次、日期、父批次、操作人、关闭父批次、备注是共享的；
- 每一瓶有自己的：`condition`（条件/瓶标签）、`target_volume_ml`、
  `target_density`（可空，空则取工艺表）、`additive`、`culture_type`、
  `note`、`mix_type`（可空，空则按 `medium+v1` 自动生成）；
- 提交后生成**一个 `SPLIT` 动作**，输入为父批次、输出为 N 个新批次；
- 每瓶各生成一个批次、一个标签、一条 `passage_bottle` 行；
- 父批次的计数与判定仍只有一条 `count_record`；多瓶各自配方不进
  `count_record` 的单一 c2/v1 字段，而进 `passage_bottle` 与 `action.params_json`。

### 3.1 表

```sql
CREATE TABLE IF NOT EXISTS passage_bottle(
    bottle_id          INTEGER PRIMARY KEY AUTOINCREMENT,
    action_id          INTEGER NOT NULL,
    batch_id           TEXT NOT NULL,
    condition          TEXT DEFAULT '',
    c2                 REAL,
    v2                 REAL,
    v1                 REAL,
    medium_volume      REAL,
    mix_type           TEXT DEFAULT '',
    additive           TEXT DEFAULT '',
    culture_type       TEXT DEFAULT '',
    label_path         TEXT,
    label_fields_json  TEXT DEFAULT '{}',
    note               TEXT DEFAULT '',
    created_at         TEXT NOT NULL
);
```

### 3.2 接口

`POST /api/passage/calc` 与 `POST /api/passage` 在请求体带 `bottles`（非空列表）时
进入多瓶模式；否则保持原来的单瓶行为。

共享字段：`raw_counts`、`date`、`cell_line`、`passage`、`parent_batch_id`、
`operator`、`note`、`close_parent`、`force`、`review_session_key`。

`bottles` 每项：

```json
{
  "condition": "低血清",
  "target_volume_ml": 50,
  "target_density": 0.5,
  "mix_type": "",
  "additive": "",
  "culture_type": "SUSP",
  "note": ""
}
```

- `target_volume_ml` 必填且 > 0；
- `target_density` 可空；空则按 `date` 取工艺表 C2；
- 每个瓶的 `V1 / 培养基 / 是否可行` 独立计算；
- 多瓶时顶层 `target_volume_ml`、`target_density`、`mix_type`、`additive`、
  `culture_type` 不再作为配方来源；
- 父批次可靠性判定与单瓶共用同一套规则；Warning/Error 时整个多瓶操作先暂存到
  `/tmp` 待复核（与单瓶相同），**不会只写入一部分瓶**；
- `force=true` 时强制记录全部瓶；统计复核通过时也记录全部瓶。

`/api/passage/calc` 多瓶响应增加：

```json
{
  "bottles": [
    {
      "index": 0,
      "condition": "低血清",
      "culture_type": "SUSP",
      "note": "",
      "recipe": {
        "c2": 0.5, "v2": 50.0, "v1": 9.9, "medium": 40.1,
        "mix_type": "40.1+9.9", "feasible": true
      }
    }
  ]
}
```

`/api/passage` 多瓶成功响应增加 `outputs`（顺序与 `bottles` 一致）：

```json
{
  "recorded": true,
  "action_id": 12,
  "batch_id": "第一瓶批次号",
  "outputs": [
    {
      "batch_id": "第一瓶批次号",
      "condition": "低血清",
      "culture_type": "SUSP",
      "note": "",
      "recipe": { "...": "同上" },
      "label": { "filename": "...", "url": "/api/label/...", "preview_url": "/api/preview/..." }
    }
  ]
}
```

## 4. 生长实验表

```sql
CREATE TABLE IF NOT EXISTS growth_experiment(
    experiment_id INTEGER PRIMARY KEY AUTOINCREMENT,
    name          TEXT NOT NULL,
    cell_line     TEXT NOT NULL,
    started_at    TEXT NOT NULL,          -- ISO 本地时间
    planned_days  INTEGER,
    status        TEXT NOT NULL DEFAULT 'ACTIVE',  -- ACTIVE/COMPLETED/ABORTED
    note          TEXT DEFAULT '',
    created_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS growth_arm(
    arm_id        INTEGER PRIMARY KEY AUTOINCREMENT,
    experiment_id INTEGER NOT NULL,
    batch_id      TEXT NOT NULL,
    condition     TEXT NOT NULL DEFAULT '',
    note          TEXT DEFAULT '',
    created_at    TEXT NOT NULL,
    UNIQUE(experiment_id, batch_id)
);

CREATE TABLE IF NOT EXISTS growth_measurement(
    measurement_id INTEGER PRIMARY KEY AUTOINCREMENT,
    experiment_id  INTEGER NOT NULL,
    arm_id         INTEGER NOT NULL,
    action_id      INTEGER NOT NULL,
    measured_at    TEXT NOT NULL,          -- ISO 本地时间
    note           TEXT DEFAULT '',
    created_at     TEXT NOT NULL
);
```

- 一个 `arm` 对应一瓶/一个批次；同 `condition` 的多瓶是重复；
- 一次测量 = 一条 `action(type=COUNT)` + 一条 `count_record` + 一条
  `growth_measurement`；
- `count_record.batch_id` 是被测瓶的批次；`c2/v2/v1/medium/label_path` 为空；
  `verdict` 取 `NORMAL` / `WARNING` / `ERROR`；
- `action_date` 是 `measured_at` 的日期部分；`action.params_json` 保存
  `experiment_id / arm_id / measured_at`；
- 经过时间不落库，用 `measured_at - experiment.started_at` 计算。

## 5. 生长实验接口

### 5.1 创建 / 列表 / 详情

`POST /api/growth/experiments`

```json
{
  "name": "CHO 生长对比 202612",
  "cell_line": "CELL_LINE_X",
  "started_at": "2026-12-19T09:00:00",
  "planned_days": 21,
  "note": ""
}
```

`GET /api/growth/experiments` → 实验列表（含瓶数、测量数、最近测量时间）。

`GET /api/growth/experiments/<id>` → `experiment`、`arms`、`measurements`、
`plot_available`。

`PATCH /api/growth/experiments/<id>` → 改 `status`（`ACTIVE/COMPLETED/ABORTED`）
或 `note`。

### 5.2 加瓶

`POST /api/growth/experiments/<id>/arms`

```json
{"batch_id": "CELL_LINE_X-P6-20261219-01", "condition": "对照组", "note": ""}
```

- 批次必须存在；细胞系必须与实验一致；
- 同一实验同一批次不能重复；
- `condition` 为空时，若该批次有最近一次多瓶传代的 `condition`，自动沿用它。

### 5.3 记录测量

`POST /api/growth/experiments/<id>/measurements`

```json
{
  "measured_at": "2026-12-20T09:30:00",
  "operator": "tester",
  "note": "",
  "measurements": [
    {"arm_id": 1, "raw_counts": [2.50, 2.60, 2.45], "note": ""}
  ]
}
```

- 允许多次测量落在同一天；不设唯一性约束；
- 每个 `arm_id` 必须属于该实验；
- 计数仍用现有空格/逗号分隔解析与 RD/CV 判定；
- Warning/Error **不拦截**，照常保存，响应带 `verdict`；
- 整批要么全写入，要么全不写入（单事务）；
- `measured_at` 不得早于实验 `started_at`。

### 5.4 曲线数据与绘图

`GET /api/growth/experiments/<id>/series?include_warning=1&include_error=1`

- 返回实验、瓶列表与按时间排序的点；
- 每个点：`arm_id`、`batch_id`、`condition`、`measured_at`、
  `elapsed_hours`、`elapsed_days`、`avg_density`、`rd`、`cv`、`n`、
  `verdict`、`raw_counts`、`note`；
- `include_warning=0` / `include_error=0` 在服务端过滤。

`GET /api/growth/experiments/<id>/plot.png?scale=linear&include_warning=1&include_error=1`

- 调用 `server/growth_plot.py::render_growth_plot(series, scale=...)`；
- 函数未实现时返回 501 JSON，客户端显示「绘图接口待接入」；
- 实现者用 matplotlib 生成 PNG 字节；详见
  [growth-plot-interface.md](growth-plot-interface.md)。

## 6. 客户端页面

### 6.1 普通传代

- 顶部增加「一次分装多瓶」开关；
- 打开后隐藏单瓶的 C2/配比/添加物/培养类型/目标体积输入，改为瓶列表；
- 每行：条件、目标体积、目标密度（可空）、添加物、培养类型、删除；
- 「添加一瓶」增加一行；
- 计算结果按瓶列出 V1 / 培养基 / 是否可行；
- 记录后每瓶给出批次号与标签；第一瓶仍显示标签预览，其余瓶提供独立下载；
- 关闭开关恢复原单瓶界面，不丢共享字段。

### 6.2 生长实验

一个视图内分三块：

1. 新建实验：名称、细胞系、开始时间、计划天数、备注；
2. 选择实验；详情显示臂（瓶）列表、添加瓶（批次 + 条件）；
3. 测量：
   - 时间（默认现在）、操作人、备注；
   - 每个臂一行计数输入；空行跳过；
   - 保存后提示每条判定的 NORMAL/WARNING/ERROR；
   - 保存后刷新测量列表；
4. 曲线：
   - 「忽略未通过数据」勾选（对应 `include_warning=0&include_error=0`）；
   - 线性/对数纵轴；
   - 绘图接口可用时显示图片；否则显示接口文档提示。

### 6.3 导航

- 一级「细胞操作」包含二级「普通传代」「生长实验」「密度规划」；
- 一级「批次谱系」保留；
- 数据复核仍是普通传代页上的按钮。

## 7. 校验与边界

- 多瓶传代：`bottles` 为空/非列表 → 400；每瓶体积 ≤ 0 → 400；
- 多瓶传代：父批次不存在 → 400；细胞系/代次不连续只警告不拦截；
- 生长实验：名称为空、细胞系为空、`started_at` 无法解析 → 400；
- 加瓶：批次不存在 → 404/400；细胞系不一致 → 400；重复批次 → 400；
- 测量：`measured_at` 无法解析或早于 `started_at` → 400；空 measurements → 400；
- 测量：`arm_id` 不属于实验 → 400；计数非法 → 400；
- 所有接口沿用现有 `{ok, error}` 错误格式与 400/404/500 约定。

## 8. 验收与测试

- 核心：多瓶配方计算、`passage_bottle`、生长实验表 CRUD、
  多瓶 SPLIT 动作的 1→N 边、生长测量落库、series 过滤与 elapsed 计算；
- HTTP：多瓶传代创建 N 个批次和 N 个标签、只产生一个 action；
  生长实验创建/加瓶/测量/详情/series/plot 未接入 501；
- 客户端：细胞操作二级标签切换、多瓶输入与结果、生长实验创建/加瓶/测量；
- 现有 334 项测试全部通过（导航相关断言随新结构更新）。

## 9. 迁移

- 只新增表，不改旧表列；`SCHEMA_VERSION` 升到 2；
- 已有数据库启动时自动建新表并补 `qc.ci.halfwidth` 等默认配置；
- 旧单瓶传代记录仍按原方式读取。

# 转染 DNA/PEI 用量计算器

> 状态：已实现 P0 计算增强、P1 转染记录与 P2 读数/操作卡。
> 模块：`server/transfection.py`；接口：`/api/transfection/defaults`、
> `/api/transfection/calc`、`/api/transfection/runs`（含读数、操作卡、管标签）；
> 客户端：细胞操作 → 转染用量。
> 定位：**计算接口始终只算不写**；只有显式「保存为转染记录」才会创建
> `TRANSFECT` 动作、可选输出批次和配方快照；效率/存活率读数与操作卡/管标签
> 都基于已保存的快照。
> 批量实验方案（长表 CSV 导入、按每 10⁶ 细胞算实际 DNA、稀释/浓缩、A4 每页 6 框
> 操作指导表、CSV/XLSX 导出）见 [transfection-plan.md](transfection-plan.md)。

## 1. 目标与非目标

### 目标

- 按实验室 SOP 输入容器、孔数、每孔 DNA 用量、DNA/PEI 母液浓度和 PEI:DNA 质量比；
- 算出每孔与总量的 DNA、PEI、稀释液体积，以及需要配制的复合物体积；
- **双管分液**：直接给出 DNA 管与 PEI 管各要加多少稀释液，以及两管各自的总体积；
- **复合物体积口径**显式化：区分「最终总体积（含 DNA/PEI）」「每管各加的稀释液」
  与「每管最终体积（含母液）」，
  并在结果里始终给出最终体积，避免 SOP 写法不同导致的歧义；
- **板型预设**：6/12/24/96 孔板、10 cm 皿、T25/T75 的示例配方，可一键填入；
- **移液可行性**：母液用量低于移液下限时给出 1:N 预稀释建议（工作液浓度、
  所需体积、建议配制体积与取液量），并说明如何保持最终体积不变；
- **一板多组**：同一块板上不同孔组用不同质粒/剂量时，每组独立出配方并给出合计；
- **保存转染记录**：把本次配方、来源批次、试剂批号和操作人保存为
  `TRANSFECT` 动作；可选建立转染后批次并写入批次谱系；
- **快照可回溯**：记录保存时的 SOP 默认值、预设来源、每组输入与每组配方，
  以后回看不需要按当前配置重算；
- **转染后读数**：按分组记录转染效率与存活率（可填多个重复孔），复用传代的
  RD/CV 判据给出 Normal/Warning/Error；
- **操作卡与管标签**：按已保存快照生成可打印操作卡，以及 DNA/PEI 管的 BMP 标签
  （复用现有标签尺寸、DPI 与字体）；
- 支持损耗余量（如 10%），方便一次配多孔 master mix；
- SOP 参数放进 `process_config`，与传代工艺一样按 `effective_from` 追溯；
- 在客户端二级视图「转染用量」和 `/settings` 页面都能使用/修改。

### 非目标

- 不自动判定转染是否成功，也不记录未转染/阳性对照等对照类型；
- 不做跨实验统计、趋势图或 CSV 导出（后续）；
- 不自动把来源批次标记为已用尽；来源批次仍可按传代/其他操作继续使用；
- 不根据记录自动反推或补齐未填的批号、操作人；
- 不根据细胞数自动反推 DNA 用量。每孔 DNA 用量是 SOP 输入；每孔细胞数只用于
  额外展示「每 10⁶ cells DNA」，不参与主计算。

## 2. 输入与单位

| 字段 | 含义 | 单位 | 说明 |
|---|---|---|---|
| `vessel_label` | 容器/板型名称 | — | 仅展示，如「6 孔板」 |
| `vessels` | 孔/皿数量 | 个 | 默认 1 |
| `cells_per_vessel` | 每孔细胞数 | cells | 可选；只用于换算展示 |
| `dna_ug_per_vessel` | 每孔 DNA 质量 | µg | 必填 |
| `dna_stock_ug_per_ul` | DNA 母液浓度 | µg/µL | 必填 |
| `pei_stock_mg_per_ml` | PEI 母液浓度 | mg/mL | 必填；1 mg/mL = 1 µg/µL |
| `pei_dna_mass_ratio` | PEI:DNA 质量比 | PEI µg / DNA µg | 必填；2 表示每 1 µg DNA 配 2 µg PEI |
| `complex_volume_ml` | 复合物体积 | mL | 必填；口径见 `complex_volume_mode` |
| `complex_volume_mode` | 复合物体积口径 | — | `final`（默认）、`per_tube` 或 `per_tube_final` |
| `dna_diluent_share_percent` | DNA 管分到的稀释液比例 | % | 0–100，默认 50；只在 `final` 口径下生效 |
| `min_pipette_volume_ul` | 移液下限 | µL | 默认 1，用于移液可行性检查 |
| `overage_percent` | 损耗余量 | % | 0–100，默认 0 |
| `date`（可选） | 按哪一天生效的 SOP 计算 | — | 接口用；默认今天 |
| `preset`（可选） | 板型预设 id | — | 只在显式给出时生效，见 2.1 |
| `groups`（可选） | 一板多组 | — | 每组覆盖自己的字段，见 2.2 |

**关于 PEI:DNA 比例**：本模块始终按质量比存/算，避免「µg : µL 还是 µg : µg」
的歧义。若 SOP 写的是「1 µg DNA : 2 µL PEI（1 mg/mL 母液）」，因为
1 mg/mL = 1 µg/µL，质量比同样是 2，结果一致；如果 PEI 母液不是 1 mg/mL，
请仍填质量比，模块会按母液浓度换算体积。

**复合物体积口径**是本次增强的重点：

- `final`：每孔混合后的**最终总体积**，已包含 DNA 与 PEI 本身体积；
  DNA/PEI 稀释液按 `dna_diluent_share_percent` 拆分；
- `per_tube`：DNA 管和 PEI 管**各加** `complex_volume_ml` 的稀释液，两管相同；
  最终体积 = 2 × 稀释液体积 + DNA 体积 + PEI 体积。
- `per_tube_final`：DNA 管和 PEI 管**各自达到** `complex_volume_ml` 的最终体积
  （含母液）；两管混合后总复合物为两倍。每管稀释液 = 每管最终体积 − 该管母液体积。

无论哪种口径，返回值都带 `final_volume_ul`，不再让使用者自己推算。

### 2.1 板型预设

预设是**示例配方**，不是某实验室的标准；用来减少重复填写，数值仍需按自己的 SOP
核对。只有请求显式传 `preset` 才生效；显式输入字段 > 预设 > 当天 SOP 默认值。

| id | 名称 | 每孔 DNA（µg） | 复合物体积（mL） |
|---|---|---|---|
| `6well` | 6 孔板 | 2.0 | 0.2 |
| `12well` | 12 孔板 | 1.0 | 0.1 |
| `24well` | 24 孔板 | 0.5 | 0.1 |
| `96well` | 96 孔板 | 0.1 | 0.02 |
| `dish10cm` | 10 cm 皿 | 10.0 | 1.0 |
| `t25` | T25 瓶 | 5.0 | 0.5 |
| `t75` | T75 瓶 | 20.0 | 1.5 |

每个预设只提供 `vessel_label`、`dna_ug_per_vessel`、`complex_volume_ml` 三项；
母液浓度、质量比、余量与口径仍来自 SOP。预设目前不可在页面上编辑。

### 2.2 一板多组

`groups` 是非空数组，最多 50 组；顶层字段作为每组的共同基础，组内给出的字段
覆盖基础值。每组可写 `label`（或 `name`）以及任意输入字段。

```json
{
  "vessels": 1,
  "overage_percent": 10,
  "groups": [
    {"label": "质粒 A", "vessels": 2, "dna_ug_per_vessel": 2},
    {"label": "空载", "vessels": 3, "dna_ug_per_vessel": 1,
     "complex_volume_ml": 0.1}
  ]
}
```

每组返回独立的每孔/总量/建议配制、告警与预稀释建议；顶层 `aggregate` 返回
各组 `requested` / `prepared` 的数值合计，`warnings` 带组名前缀。
分组内出现未知字段会报 400，避免字段拼错被静默忽略。

## 3. 计算

先算每孔：

```text
DNA 体积 (µL)   = 每孔 DNA (µg) / DNA 母液 (µg/µL)
PEI 质量 (µg)   = 每孔 DNA (µg) × PEI:DNA 质量比
PEI 体积 (µL)   = PEI 质量 (µg) / PEI 母液 (mg/mL)
```

复合物体积按口径分支：

```text
final:
  稀释液 (µL)      = 复合物体积 (mL) × 1000 − DNA 体积 − PEI 体积
  DNA 管稀释液     = 稀释液 × dna_diluent_share_percent / 100
  PEI 管稀释液     = 稀释液 − DNA 管稀释液
  最终体积 (µL)    = 复合物体积 (mL) × 1000

per_tube:
  DNA 管稀释液     = 复合物体积 (mL) × 1000
  PEI 管稀释液     = 复合物体积 (mL) × 1000
  稀释液 (µL)      = 2 × 复合物体积 (mL) × 1000
  最终体积 (µL)    = 2 × 复合物体积 (mL) × 1000 + DNA 体积 + PEI 体积

per_tube_final:
  DNA 管稀释液     = 复合物体积 (mL) × 1000 − DNA 体积
  PEI 管稀释液     = 复合物体积 (mL) × 1000 − PEI 体积
  稀释液 (µL)      = DNA 管稀释液 + PEI 管稀释液
  最终体积 (µL)    = 2 × 复合物体积 (mL) × 1000
```

每管总体积 = 该管母液体积 + 该管稀释液体积。总量按孔数 `vessels` 放大；
含损耗余量时，所有组分再乘 `1 + overage_percent / 100`，双管分液也按同比例放大。
返回里分三组：

- `per_vessel`：每孔精确用量（含 `final_volume_ul` 与双管字段）；
- `requested`：不含余量的总量；
- `prepared`：按余量放大后的建议配制量。

若每孔细胞数给出，额外返回 `dna_ug_per_million_cells`（不参与主计算）。

### 3.1 移液下限与预稀释

移液下限默认 1 µL，按「**建议配制**」量检查（母液是配 master mix 时统一移取的，
不是按每孔分别移取）：

- DNA / PEI 母液总量低于下限 → 生成 `dilution_advice`，给出 1:N 工作液浓度、
  所需工作液体积、建议配制体积、取母液量，以及换用工作液后该管稀释液要减少多少
  才能保持最终体积不变；
- 单管稀释液总量或每孔加入体积低于下限 → 只告警，不擅自改配方，提示增大复合物
  体积、减少孔数或调整分液比例。

示例：1 孔、每孔 DNA 0.1 µg、DNA 母液 1 µg/µL、复合物体积 0.02 mL（`final`），
DNA 母液总量 0.1 µL 低于 1 µL 下限：

```text
建议 1:10 预稀释成 0.1 µg/µL 工作液，需 1.0 µL；
建议配制 10 µL（取 1 µL 母液 + 9 µL 稀释液）；
换用工作液时 DNA 管稀释液减少 0.9 µL，最终体积不变。
```

### 3.2 例子

2 孔 6 孔板，每孔 2 µg DNA，DNA 母液 1 µg/µL，PEI 母液 1 mg/mL，
PEI:DNA 质量比 2，复合物体积 0.2 mL（`final`），损耗余量 10%：

```text
每孔：DNA 2 µg（2 µL）、PEI 4 µg（4 µL）、稀释液 194 µL（DNA 管 97 + PEI 管 97）、
      DNA 管总体积 99 µL、PEI 管总体积 101 µL、最终体积 200 µL
2 孔不含余量：DNA 4 µg（4 µL）、PEI 8 µg（8 µL）、稀释液 388 µL
      （DNA 管 194 + PEI 管 194）、最终体积 400 µL
含 10% 余量：DNA 4.4 µg（4.4 µL）、PEI 8.8 µg（8.8 µL）、
      稀释液 426.8 µL（DNA 管 213.4 + PEI 管 213.4）、最终体积 440 µL
```

同一配方若 SOP 写的是「每管各加 0.2 mL 稀释液」（`per_tube`），则每管稀释液
200 µL、每孔最终体积 406 µL。

## 4. SOP 默认值

默认值存在 `process_config`，键名如下。它们是示例值，不是某实验室的标准配方；
请在 `/settings` 的「转染 DNA/PEI 默认参数」区域改成自己的 SOP。

| 配置键 | 示例值 | 含义 |
|---|---|---|
| `transfection.vessel_label` | `6 孔板` | 默认板型名称 |
| `transfection.dna_ug_per_vessel` | `2.0` | 每孔 DNA（µg） |
| `transfection.dna_stock_ug_per_ul` | `1.0` | DNA 母液（µg/µL） |
| `transfection.pei_stock_mg_per_ml` | `1.0` | PEI 母液（mg/mL） |
| `transfection.pei_dna_mass_ratio` | `2.0` | PEI:DNA 质量比 |
| `transfection.complex_volume_ml` | `0.2` | 复合物体积（mL），口径见下一行 |
| `transfection.complex_volume_mode` | `final` | `final`、`per_tube` 或 `per_tube_final` |
| `transfection.dna_diluent_share_percent` | `50` | DNA 管稀释液比例（%） |
| `transfection.min_pipette_volume_ul` | `1.0` | 移液下限（µL） |
| `transfection.overage_percent` | `0` | 默认损耗余量（%） |

- 与传代 C2 一样，配置按 `effective_from` 生效；改配置不会影响已保存的传代记录；
- 计算器不保存历史结果，因此每次计算都用「当天生效」的配置；
- 计算请求里显式传入的字段优先于配置；缺失/空值字段才回落到配置；
- 配置写入会校验范围（例如余量 0–100、母液浓度 > 0、口径只能是 `final/per_tube/per_tube_final`），
  未知的 `transfection.*` 键会被拒绝。

## 5. API

### 5.1 读取默认值

```http
GET /api/transfection/defaults?date=2026-12-30
```

```json
{
  "ok": true,
  "date": "2026-12-30",
  "defaults": {
    "vessel_label": "6 孔板",
    "dna_ug_per_vessel": 2.0,
    "dna_stock_ug_per_ul": 1.0,
    "pei_stock_mg_per_ml": 1.0,
    "pei_dna_mass_ratio": 2.0,
    "complex_volume_ml": 0.2,
    "complex_volume_mode": "final",
    "dna_diluent_share_percent": 50.0,
    "min_pipette_volume_ul": 1.0,
    "overage_percent": 0.0
  },
  "presets": [
    {"id": "6well", "name": "6 孔板", "vessel_label": "6 孔板",
     "dna_ug_per_vessel": 2.0, "complex_volume_ml": 0.2}
  ]
}
```

### 5.2 计算

```http
POST /api/transfection/calc
Content-Type: application/json
```

请求可以只带部分字段，其余从当前日期生效的 SOP 默认值补齐。显式字段示例：

```json
{
  "vessel_label": "6 孔板",
  "vessels": 2,
  "cells_per_vessel": 2000000,
  "dna_ug_per_vessel": 2,
  "dna_stock_ug_per_ul": 1,
  "pei_stock_mg_per_ml": 1,
  "pei_dna_mass_ratio": 2,
  "complex_volume_ml": 0.2,
  "complex_volume_mode": "final",
  "dna_diluent_share_percent": 50,
  "min_pipette_volume_ul": 1,
  "overage_percent": 10
}
```

响应核心字段：

```json
{
  "ok": true,
  "per_vessel": {
    "dna_ug": 2.0,
    "dna_volume_ul": 2.0,
    "pei_ug": 4.0,
    "pei_volume_ul": 4.0,
    "complex_volume_ml": 0.2,
    "final_volume_ul": 200.0,
    "diluent_volume_ul": 194.0,
    "tube_a_diluent_ul": 97.0,
    "tube_b_diluent_ul": 97.0,
    "tube_a_volume_ul": 99.0,
    "tube_b_volume_ul": 101.0,
    "cells_per_vessel": 2000000.0,
    "dna_ug_per_million_cells": 1.0
  },
  "requested": {
    "vessels": 2.0,
    "dna_ug": 4.0,
    "dna_volume_ul": 4.0,
    "pei_ug": 8.0,
    "pei_volume_ul": 8.0,
    "complex_volume_ml": 0.4,
    "final_volume_ul": 400.0,
    "diluent_volume_ul": 388.0,
    "tube_a_diluent_ul": 194.0,
    "tube_b_diluent_ul": 194.0
  },
  "prepared": {
    "vessels": 2.2,
    "dna_ug": 4.4,
    "dna_volume_ul": 4.4,
    "pei_ug": 8.8,
    "pei_volume_ul": 8.8,
    "complex_volume_ml": 0.44,
    "final_volume_ul": 440.0,
    "diluent_volume_ul": 426.8,
    "tube_a_diluent_ul": 213.4,
    "tube_b_diluent_ul": 213.4,
    "overage_percent": 10.0
  },
  "warnings": [],
  "dilution_advice": [],
  "inputs": {},
  "defaults_used": []
}
```

- `defaults_used` 列出本次用了 SOP 默认值的字段，`preset_used` 列出用了板型预设的字段；
- 响应里还有 `units` 字段，逐项说明单位，避免前端硬编码单位；
- `preset` 回显本次使用的预设 id（未用为 `null`）；
- `dilution_advice` 每项含 `reagent`、`dilution_factor`、`working_concentration`、
  `working_volume_needed_ul`、`prepare_volume_ul`、`stock_volume_ul`、
  `diluent_volume_ul`、`extra_volume_ul`、`tube_diluent_after_ul` 等字段；
  `tube_diluent_after_ul` 为 `null` 表示当前分液比例下无法在不增加最终体积的前提下
  换用该工作液。

### 5.3 预设与分组

```http
POST /api/transfection/calc
```

```json
{"preset": "96well", "vessels": 20, "overage_percent": 0}
```

响应会带 `"preset": "96well"`、`preset_used: ["vessel_label",
"dna_ug_per_vessel", "complex_volume_ml"]`，未显式给出的其余字段回落到 SOP 默认值。

```json
{
  "vessels": 1,
  "overage_percent": 0,
  "groups": [
    {"label": "A", "vessels": 2, "dna_ug_per_vessel": 2},
    {"label": "B", "vessels": 3, "dna_ug_per_vessel": 1}
  ]
}
```

分组响应的顶层不再有单个 `per_vessel`，而是 `groups` 数组：
每项带 `label`、`inputs`、`per_vessel`、`requested`、`prepared`、
`warnings`、`dilution_advice`、`overrides`；`aggregate.requested` 与
`aggregate.prepared` 是各组对应字段的合计；`warnings` 为带组名前缀的汇总。

### 5.4 错误

- 非法数字、缺失必填字段、孔数不是正整数：HTTP 400，`error` 给出中文字段名；
- `complex_volume_mode` 不是 `final/per_tube/per_tube_final`、分液比例不在 0–100、
  移液下限 ≤ 0：HTTP 400；
- 复合物体积小于 DNA + PEI 体积之和：HTTP 400，说明还差多少；
- 未知板型预设、分组未知字段、空分组、超过 50 组：HTTP 400；
- 未知/越界的配置键：`POST /api/config` 返回 HTTP 400。

## 6. 转染记录（P1）

### 6.1 数据模型与动作

新增三张表（数据库 `user_version` 升到 4，只加表，不改旧表列）：

| 表 | 内容 |
|---|---|
| `transfection_run` | 一次转染：`action_id`、来源批次 `batch_id`、可选输出批次 `output_batch_id`、板型、日期、操作人、备注、DNA/PEI 批号、SOP 快照 `config_json` |
| `transfection_group` | 每组一行：`run_id`、`label`、该组解析后的输入 `inputs_json`、该组配方快照 `recipe_json` |
| `transfection_measurement` | 转染后读数：`run_id`、`group_id`、测量时间、小时数、效率/存活率原始重复值、均值、RD/CV、判定、方法、备注 |

单组也会写一条 `transfection_group`，所以读取路径始终一致。

保存动作会在同一个事务里完成：

1. 若 `create_output` 为真，按现有批次编号模板生成并创建输出批次：沿用来源批次的
   细胞系与代次，备注「转染自 <来源批次>」，`culture_type` 传 `TX`（仅在模板含
   `{type}` 时出现在编号里）；
2. 创建一条 `TRANSFECT` 动作：来源批次为 `INPUT`；输出批次（若创建）为 `OUTPUT`；
3. 写入 `transfection_run` 与每个 `transfection_group` 的快照。

来源批次**不会被自动标记为已用尽**。`create_output` 默认为真，因此默认会在批次谱系
里看到一条 `TRANSFECT` 边；若设为假，则只记录动作与配方，不新增批次，谱系图里也
不会有边（批次动作流水里仍能看到 `TRANSFECT`）。

`config_json` 保存：计算日期、当时的 SOP 默认值、使用的预设、`defaults_used`、
`preset_used` 与合并后的基础输入。以后回看只读快照，不再按当前配置重算。
试剂批号（`dna_lot`、`pei_lot`）与操作人保存在 `transfection_run` 上，均可为空。

### 6.2 保存接口

```http
POST /api/transfection/runs
Content-Type: application/json
```

请求体 = 5.2 的计算字段 + 以下记录字段：

| 字段 | 说明 |
|---|---|
| `batch_id` | 必填，来源细胞批次，必须已存在 |
| `date` | 转染日期；同时用作 SOP 生效日期；缺省今天 |
| `operator`、`note` | 操作人、备注 |
| `dna_lot`、`pei_lot` | DNA / PEI 批号，可选，最多 80 字符 |
| `create_output` | 是否创建转染后批次，默认真 |

```json
{
  "batch_id": "SUSPCELL_LINE_Y-P6-20261130-01",
  "vessel_label": "6 孔板",
  "vessels": 2,
  "dna_ug_per_vessel": 2,
  "dna_stock_ug_per_ul": 1,
  "pei_stock_mg_per_ml": 1,
  "pei_dna_mass_ratio": 2,
  "complex_volume_ml": 0.2,
  "overage_percent": 10,
  "date": "2026-12-28",
  "operator": "tx-user",
  "dna_lot": "DNA-LOT-1",
  "pei_lot": "PEI-LOT-2",
  "create_output": true
}
```

响应：

```json
{
  "ok": true,
  "recorded": true,
  "run_id": 1,
  "action_id": 33,
  "batch_id": "SUSPCELL_LINE_Y-P6-20261130-01",
  "output_batch_id": "TXSUSPCELL_LINE_Y-P6-20261228-01",
  "run": {
    "run_id": 1,
    "action_id": 33,
    "batch_id": "SUSPCELL_LINE_Y-P6-20261130-01",
    "output_batch_id": "TXSUSPCELL_LINE_Y-P6-20261228-01",
    "vessel_label": "6 孔板",
    "performed_at": "2026-12-28",
    "operator": "tx-user",
    "dna_lot": "DNA-LOT-1",
    "pei_lot": "PEI-LOT-2",
    "config": {"defaults": {}, "preset": null, "base_inputs": {}},
    "groups": [
      {
        "label": "6 孔板",
        "inputs": {},
        "recipe": {
          "per_vessel": {},
          "requested": {},
          "prepared": {},
          "warnings": [],
          "dilution_advice": []
        }
      }
    ],
    "batch": {},
    "output_batch": {}
  },
  "result": {"per_vessel": {}, "requested": {}, "prepared": {}}
}
```

`result` 与 `/api/transfection/calc` 的返回同构，便于客户端保存后立即重绘同一份结果。
错误：缺 `batch_id`、批次不存在、来源批次缺代次却要创建输出批次、配方非法等返回 400。

### 6.3 查询接口

```http
GET /api/transfection/runs?batch_id=<批次>&limit=20
GET /api/transfection/runs/<run_id>
```

- 列表按 `run_id` 倒序，返回 `count` 与 `runs`；每个 run 带 `groups` 的组名与输入，
  不返回完整配方；`batch_id` 过滤同时匹配来源批次和输出批次；
- 详情返回完整配方快照、`config`、来源批次与输出批次，并附带 `measurements`；
- 未知 `run_id` 返回 404。

## 7. 转染后读数与操作卡（P2）

### 7.1 读数记录与重复孔 QC

`transfection_measurement` 按「转染记录 + 分组」保存一次读数：

- `efficiency_values`、`viability_values` 至少填一项；可以是单个数字、数组，或
  空格/逗号分隔的字符串；每个值 0–100，最多 50 个重复值；
- 均值、RD、CV 复用 `functions.reliability_metrics`，判定复用
  `functions.analyze_reliability`（n=1 给警告、n=2 只看 RD、n≥3 看 RD 与 CV），
  阈值取**测量日期**当天生效的 `qc.*` 配置；
- 判定存为 `NORMAL` / `WARNING` / `ERROR`，只用于提示重复孔是否可用，
  不自动判断转染是否成功；
- `measured_at` 为 ISO 日期或时间（缺省当前时间）；`hours_after` 可选、必须 > 0；
  `method`、`note`、`operator` 可选；
- 同一条记录/分组可以多次测量（例如 24 h 与 48 h），不做覆盖。

### 7.2 读数接口

```http
POST /api/transfection/runs/<run_id>/measurements
```

```json
{
  "group_id": 1,
  "efficiency_values": "80 82 78",
  "viability_values": [90, 92],
  "measured_at": "2026-12-30T10:00:00",
  "hours_after": 48,
  "method": "flow",
  "operator": "tx-user",
  "note": ""
}
```

- `group_id`：转染记录只有一组时可省略，多组时必填，且必须属于该记录；
- 缺 group、非数字/越界百分比、效率与存活率都为空、未知 run/group 分别返回
  400 / 404；
- 响应 `measurement` 含 `measurement_id`、`group_id`、`group_label`、
  `measured_at`、`hours_after`、两种值的原始数组、均值、RD、CV、判定、
  `method`、`note`、`operator`。

```http
GET /api/transfection/runs/<run_id>/measurements
```

返回 `count` 与 `measurements`；`GET /api/transfection/runs/<run_id>` 的
`run.measurements` 也包含同一批读数。

### 7.3 操作卡与管标签

```http
GET /api/transfection/runs/<run_id>/card
GET /api/transfection/runs/<run_id>/labels/<group_id>/dna
GET /api/transfection/runs/<run_id>/labels/<group_id>/pei
```

- **操作卡**返回可打印 HTML（只读快照，不重新计算）：记录信息、每组每孔与
  建议配制表、双管分液、预稀释建议与告警；页面带「打印」按钮，手机/实验室电脑
  用浏览器打开即可打印；
- **管标签**返回现有标签打印机用的 BMP（沿用 `config.toml` 的尺寸、DPI、字体与
  边距）；三行分别是 `TX#记录 组 DNA/PEI`、母液体积、稀释液体积，取建议配制量；
  加 `?download=1` 走附件下载；
- 标签生成不新增记录，也不改配方；
- 操作卡与标签都基于已保存的快照；未保存的配方没有卡片。

## 8. 界面

客户端「细胞操作」下二级视图「转染用量」：

1. 进入视图时从 `/api/transfection/defaults` 预填 SOP 默认值，并加载板型预设下拉框；
2. 「板型预设」选中后填入板型、每孔 DNA 与每孔复合物体积，其余字段仍可手改；
3. 可临时修改孔数、细胞数、DNA/PEI 参数、复合物体积口径、DNA 管稀释液比例、
   移液下限和余量；
4. 「一板多组（可选）」可添加/清除分组行：每组可单独填组名、孔数、每孔 DNA 与
   每孔复合物体积，留空字段沿用上方输入；
5. 点「计算用量」后显示每孔用量、总量和（有余量时的）建议配制量；每段都带
   双管稀释液分配、单管总体积与最终体积；一板多组时逐组显示并给出各组总计；
6. 「重新载入默认值」按当前 SOP 覆盖预填值（不覆盖手改过的字段，除非手动重置）；
7. 结果只展示，不写库；状态栏明确提示「只计算，未写入记录」；
8. 「保存本次转染」区域选择来源细胞批次、填写 DNA/PEI 批号、操作人与备注，
   勾选「转染后建立新批次（写入谱系）」；点「保存为转染记录」后才写入动作、
   批次与配方快照；
9. 保存成功后重新显示服务端返回的配方结果，并刷新「最近转染记录」与批次下拉框；
   「最近转染记录」显示记录号、日期、板型、组数、来源/输出批次、批号与操作人。
10. 最近记录下方可选一条转染记录和分组，填写转染效率/存活率（重复孔用空格或
    逗号分隔）、转染后小时数、测量方法、操作人与备注，保存后显示均值与
    RD/CV 判定；
11. 「打开操作卡」「DNA 管标签」「PEI 管标签」分别打开当前记录的 HTML 操作卡
    与当前分组的 BMP 管标签；

服务端 `/settings` 页面和客户端「高级设置」也可以修改同一批 SOP 参数，包括
复合物体积口径、DNA 管稀释液比例与移液下限。

![转染用量计算器（2026-12-30 部署版；结果与保存区在下方）](screenshots/transfection-calc.png)

## 9. 测试

- 核心：默认值解析、每孔体积、总量、按 10% 余量放大、不同 PEI 母液浓度换算、
  细胞数换算、双管分液与比例拆分、`per_tube` / `per_tube_final` 口径与最终体积、板型预设、
  移液下限与预稀释建议（含保持最终体积的稀释液调整）、一板多组与合计、
  转染记录落库（TRANSFECT 动作、输入/输出边、输出批次、配方快照、按批次查询）、
  读数落库、重复孔均值/RD/CV、分组归属校验、
  复合物体积不足/孔数非整数/DNA 为 0/余量越界/口径非法/比例越界等拒绝情况；
- HTTP：默认值读取（含新配置键与预设列表）、部分字段回落默认值、显式字段覆盖、
  板型预设覆盖与 `preset_used`、双管字段、`per_tube` / `per_tube_final`、分组与合计、预稀释建议、
  保存/查询转染记录、输出批次与谱系、不建输出批次、缺批次与未知记录的错误分支、
  保存/查询读数、重复孔指标、操作卡 HTML、DNA/PEI 管标签 BMP 与附件下载、
  400 分支、SOP 配置按生效日期读取、口径/比例/未知配置键被拒；
- 客户端：视图切换、默认值预填（含口径与移液下限）、预设选择、双管分液显示、
  移液告警显示、口径切换、一板多组显示与清空、保存转染记录、最近记录显示、
  不建输出批次、缺少来源批次提示、保存读数与重复孔 QC 显示、打开操作卡/管标签、
  非法输入提示、返回传代页。

当前完整测试项数：核心 172、HTTP 226、客户端 195，共 593 项
（含转染实验方案相关用例，详见 [transfection-plan.md](transfection-plan.md)）。

## 10. 后续

- 跨实验/跨批号的效率趋势、CSV 导出与更细的对照类型；
- 板布局图（孔位到组/质粒的映射）与孔位级读数；
- 操作卡/标签的模板化与自定义尺寸（目前复用传代标签的 20×10 mm 配置）；
- 板型预设目前是内置示例；后续若实验室需要维护自己的预设，再考虑按
  `effective_from` 存储；
- 不把转染配方和细胞计数/生长速率自动耦合，避免隐藏假设。

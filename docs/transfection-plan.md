# 转染实验方案（批量导入、计数调整与操作指导表）

> 状态：已实现。
> 模块：`server/transfection_plan.py`（计算/CSV）、`server/transfection_plan_page.py`（HTML）、
> `server/transfection_plan_export.py`（CSV/XLSX）。
> 页面：`/transfection/plans`、`/transfection/plans/<id>`、`/transfection/plans/<id>/sheet`。
> 数据库：新增 `transfection_plan`，`user_version` 升到 5；依赖新增 `openpyxl>=3.1`。
> 项目层（3 组/10 mL 生物反应管/双质粒/过程追踪）见
> [cho-project.md](cho-project.md)，项目层把 `user_version` 升到 6。

## 1. 目标与非目标

### 目标

- 用**长表 CSV**一次导入很多实验条件，条件里可以有**任意多个质粒**（共转染）；
- 转染前细胞计数 → 逐条件比较实测密度与目标密度 → 决定稀释、浓缩或不调整；
- 按「每 10⁶ 细胞 DNA 用量」计算实际 DNA：`实际 DNA = 每孔实际细胞数 × 剂量`；
- 独立 Web 页面展示方案，并可打开可打印的 **A4 操作指导表**（每页 6 个条件框，
  超过 6 个自动分页）；
- 导出方案元数据与计算明细为 **CSV / XLSX**；
- 方案独立保存、可反复改计数结果；执行后可保存为一条转染记录
  （`TRANSFECT` 动作 + 配方快照 + 可选输出批次）。

### 非目标

- 导入只支持 CSV 长表，不支持 xlsx 导入；xlsx 仅用于导出；
- 一个方案只用一组细胞悬液计数（plan 级 `measured_density`）；不同细胞系请分别建方案；
- 共转染的多个质粒**共用 DNA 稀释管**，不计算每个质粒各自的独立稀释管；
- 不做板布局图、孔位级追踪、跨方案趋势图或统计；
- 不自动判断转染是否成功，也不记录对照类型；
- 方案一旦保存为转染记录就不能再修改（快照不可变）。

## 2. 工作流程

1. 在 `/transfection/plans` 新建方案，输入方案名、日期、细胞系、操作人；
2. 上传或粘贴长表 CSV（同一 `condition_id` 多行 = 共转染）；
3. 方案会在当前 SOP 默认参数基础上解析 CSV，并把条件级生效值写入 `conditions_json`；
4. 转染前做细胞计数，在方案详情页录入 `measured_density`（×10⁶ cells/mL）后重算；
5. 查看方案的稀释/浓缩指示、每孔实际 DNA、PEI、最终体积和总量；
6. 打开独立操作指导表，或导出 CSV / XLSX；
7. 执行后，在方案详情页选择来源批次（可选建转染后批次）并「保存为转染记录」。

## 3. 计算规则

### 3.1 单位

| 量 | 单位 |
|---|---|
| `target_density` / `measured_density` | ×10⁶ cells/mL（与传代 C2 相同） |
| `seeded_volume_ml`、`medium_volume_ml`、细胞悬液体积 | mL |
| 每孔 DNA 用量 | µg / 10⁶ cells |
| DNA 母液 | µg/µL |
| PEI 母液 | mg/mL（数值等于 µg/µL） |
| 复合物体积 / 双管稀释液 | mL / µL |

### 3.2 细胞悬液调整

条件给出目标密度 `C_target`、每孔接种体积 `V_seed` 和孔数 `N`；方案级/条件级
`overage_percent`（损耗余量）同时用于细胞悬液、培养基与复合物。

```text
准备体积 V_need = N × V_seed × (1 + overage_percent / 100)

实测 C_measured > C_target（稀释）：
    取悬液体积 = C_target × V_need / C_measured
    补培养基至 V_need

实测 C_measured < C_target（浓缩）：
    取悬液体积 = C_target × V_need / C_measured
    离心弃上清至 V_need，用 V_need 培养基重悬（去上清量 = 取悬液体积 − V_need）

实测 = 目标：无需调整，取 V_need 悬液

条件未勾选「调整密度」（adjust_density=false）：
    不调整，工作密度 = C_measured，取 V_need 悬液

未录入实测密度：
    按目标密度暂算并标记 provisional；不能保存为转染记录
```

实际每孔细胞数：

```text
cells_per_well = C_working × V_seed × 10⁶
```

其中 `C_working` 在调整密度时为目标密度，不调整时为实测密度。

### 3.3 实际 DNA（按每 10⁶ 细胞）

```text
每个质粒的实际 DNA（µg/孔）
    = cells_per_well / 10⁶ × dna_ug_per_million_cells
    = C_working × V_seed × dna_ug_per_million_cells

每个质粒的母液体积（µL/孔）
    = 实际 DNA / dna_stock_ug_per_ul

建议配制量
    = 每孔量 × N × (1 + overage_percent / 100)
```

共转染时：

- 每个质粒分别按上面的公式计算；
- 总 DNA（µg/孔）= 各质粒实际 DNA 之和；
- 总 DNA 母液体积（µL/孔）= 各质粒母液体积之和；
- DNA 稀释管：`DNA 管稀释液 = 复合物总稀释液 × dna_diluent_share_percent / 100`，
  多个质粒都加在这一管；DNA 管总体积 = 总母液体积 + DNA 管稀释液；
- PEI 用量仍按**总 DNA 质量 × PEI:DNA 质量比**计算；PEI 管单独加稀释液；
- 复合物体积口径 `final`（最终总体积，含母液）、`per_tube`（每管稀释液）或
  `per_tube_final`（每管最终体积，含母液）沿用 `transfection.py` 的定义；
  最终体积始终显式给出。

### 3.4 宿主培养基与质粒稀释比例

- 「宿主培养基」指**另加入孔中的新鲜培养基**；`seeded_volume_ml` 是接种的细胞悬液
  体积，两者分开。条件合计的宿主培养基 =
  `medium_to_add_ml`（细胞悬液补液/重悬）+ `medium_volume_ml × N × (1 + 余量%)`。
- 质粒稀释比例导出两列（避免「1:N」歧义）：
  - `dna_dilution_factor = (总 DNA 母液体积 + DNA 管稀释液) / 总 DNA 母液体积`；
  - `dna_diluent_to_stock_ratio = DNA 管稀释液 / 总 DNA 母液体积`。
- 一板多质的「质粒用量/质粒稀释剂用量」在操作表中分别展示每个质粒的 µL/孔、
  µg/孔 和 DNA 管稀释液（含余量）。

### 3.5 库存检查

方案详情可填「可用细胞悬液体积」（`stock_volume_ml`，可选）。全部条件的细胞悬液
取用量之和超过该值时，方案会给出缺口警告，并阻止保存为转染记录，直到补足或调整。

## 4. 长表 CSV 格式

一行是一个「条件 × 质粒」。同一 `condition_id` 的多行必须使用相同的条件级字段
（相同的孔数、密度、体积等）；质粒名在条件内不可重复。共用 `condition_id` 表示共转染。

### 4.1 必需列

| 列 | 含义 |
|---|---|
| `condition_id` | 条件编号（任意短文本，如 A/B/C） |
| `target_density_x1e6_per_ml` | 目标密度（×10⁶ cells/mL） |
| `seeded_volume_ml` | 每孔接种细胞悬液体积（mL） |
| `medium_volume_ml` | 每孔额外宿主培养基（mL） |
| `wells` | 孔数（正整数） |
| `complex_volume_ml` | 每孔复合物体积（mL） |
| `plasmid_name` | 质粒名称 |
| `dna_ug_per_million_cells` | 每 10⁶ 细胞的 DNA 用量（µg） |
| `dna_stock_ug_per_ul` | DNA 母液浓度（µg/µL） |

### 4.2 可选列

`condition_label`、`cell_line`、`complex_volume_mode`、`dna_diluent_share_percent`、
`pei_stock_mg_per_ml`、`pei_dna_mass_ratio`、`overage_percent`、
`min_pipette_volume_ul`、`adjust_density`、`condition_note`、`target_gene`、
`plasmid_note`。

未填的可选列回落到方案级默认参数（导入时的当前 SOP 默认值）；填了条件级值就会
把该生效值写进条件。常见中文表头（条件编号、细胞系、目标密度、质粒名称、目的基因、
DNA 母液浓度等）也可识别。

### 4.3 模板与限制

页面和接口都可下载模板：`/api/transfection/plans/import-template.csv`。
模板含一个两质粒共转染条件 A 和一个单质粒条件 B。

- 文件编码：UTF-8（含 BOM）、GBK/GB18030 均可；分隔符支持逗号/分号/Tab；
- 最多 200 个条件、每条件 50 个质粒、5000 行、5 MB；
- 缺必需列、条件字段跨行冲突、质粒重复、非数字/越界/孔数非整数都会返回明确错误；
- 未知列会被忽略（不会进入方案）。

## 5. 数据模型与「方案 → 记录」

### 5.1 `transfection_plan`（数据库 `user_version = 5`）

| 列 | 内容 |
|---|---|
| `plan_id` | 方案编号 |
| `name`、`planned_at`、`cell_line`、`operator`、`note` | 方案元数据 |
| `measured_density`、`measured_at`、`stock_volume_ml` | 计数与可用悬液 |
| `settings_json` | 方案级默认参数 |
| `conditions_json` | 条件列表（含每条件质粒列表，存生效值） |
| `run_id`、`status` | 保存为转染记录后的关联与状态（PLANNED/RECORDED） |

方案在未执行前可反复更新计数/条件；`run_id` 写入后锁定不可再修改。

### 5.2 保存为转染记录

`POST /api/transfection/plans/<plan_id>/run` 或方案详情页表单：

- 要求已录入计数结果、无配方错误、无细胞悬液缺口；
- 必填 `batch_id`（来源批次）；可选 `date`、`operator`、`note`、`dna_lot`、
  `pei_lot`、`create_output`（默认真）；
- 每组（每个条件）写入 `transfection_group`，`inputs_json` 保存条件级输入与质粒列表，
  `recipe_json` 保存标准配方快照 + `plan_calculation`（细胞调整与每质粒结果）；
- 创建 `TRANSFECT` 动作，来源批次为 INPUT；`create_output` 为真时生成转染后批次并
  写 OUTPUT 边；
- 方案 `run_id` 与转染记录在**同一个数据库事务**中写入；已记录方案再次保存会失败。

保存后的转染记录在「转染用量」视图里可以继续记录效率/存活率（P2 功能），也可以
打开转染操作卡。方案本身的操作指导表仍是独立页面，不会随方案锁定而消失。

## 6. Web 页面 / API

### 6.1 页面

| 页面 | 作用 |
|---|---|
| `/transfection/plans` | 方案列表 + 新建/批量导入表单（文件上传或粘贴 CSV）+ 模板下载 |
| `/transfection/plans/<id>` | 方案详情：元数据、计数更新、稀释/浓缩与每条件明细、保存为转染记录、导出链接 |
| `/transfection/plans/<id>/sheet` | 独立操作指导表（A4 每页 6 个条件框，自动分页，打印按钮） |

Flet 客户端「转染用量」视图顶部有「转染实验方案（新页面）」按钮；根页面
`/` 与工艺设置页也提供入口。

### 6.2 JSON API

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/transfection/plans` | 方案列表（含条件/质粒计数） |
| POST | `/api/transfection/plans` | JSON 创建；至少给 `name`、`cell_line`、`csv_text` 与方案设置 |
| GET | `/api/transfection/plans/<id>` | 计算后的方案详情 |
| PATCH | `/api/transfection/plans/<id>` | 更新 `measured_density`/`measured_at`/`stock_volume_ml`/`note` 等；也支持 `csv_text` 替换条件 |
| POST | `/api/transfection/plans/<id>/run` | 保存为转染记录 |
| GET | `/api/transfection/plans/import-template.csv` | 下载长表模板 |
| GET | `/api/transfection/plans/<id>/export.csv` | CSV 导出（英文列名、长表） |
| GET | `/api/transfection/plans/<id>/export.xlsx` | XLSX 导出（三个工作表） |

方案详情返回的每个条件包含：`inputs` 原字段、`calculation`（`adjustment`、
`working_density`、`cell_stock_volume_ml`、`medium_to_add_ml`、`plasmids`、
`dna_ug_per_well_total`、`pei_*`、`final_volume_ul_*`、`dna_dilution_factor`、
`warnings`、`error`、`provisional` 等）。`totals` 给出合计与悬液缺口。

## 7. 操作指导表版式

- A4，纵向；每页 **2 列 × 3 行 = 6 个条件框**；第 7 个条件起自动另起一页；
- 每页页眉：方案名、日期、细胞系、页码；未计数或悬液不足时有标记；
- 每个条件框展示：
  - 条件名、细胞系、目标密度、孔数；
  - 密度调整结论（稀释/浓缩/不调整）、取悬液体积、补液/重悬体积、
    去上清体积、每孔实际细胞数；
  - 每孔宿主培养基、含余量的培养基量、合计（含悬液补液）；
  - 共转染质粒表：质粒/目的基因、实际 µg/孔、母液 µL/孔、母液配制 µL；
  - DNA 管（总母液 + 稀释液 + 稀释倍数）、PEI（比例、µg/孔、µL/孔、稀释液）；
  - 建议配制总量与告警。
- 页面带「打印」按钮；打印时隐藏按钮并自动按页分页；
- 有配方错误的条件显示错误信息，不阻止页面打开，但会阻止「保存为转染记录」。

![转染实验方案页面（批量导入）](screenshots/transfection-plan-page.png)

![A4 操作指导表（7 个条件，第一页 6 框）](screenshots/transfection-plan-sheet.png)

## 8. 导出

### 8.1 CSV

- 方案元数据 + 条件 + 质粒长表，一行一个条件-质粒组合；
- 英文列名，UTF-8 BOM，可直接用 Excel 打开；
- 含 `dna_ug_per_million_cells`、`dna_ug_per_well`、`dna_ug_prepared`、
  `dna_stock_volume_ul_prepared`、`dna_dilution_factor`、
  `dna_diluent_to_stock_ratio`、`pei_*`、`host_medium_total_ml` 等字段，
  以及实验日期/细胞系/目的基因/质粒用量等元数据。

### 8.2 XLSX

用 `openpyxl>=3.1` 生成三个工作表：

| 工作表 | 内容 |
|---|---|
| 实验信息 | 方案名称、日期、细胞系、操作人、实测密度、方案参数、状态、转染记录号 |
| 条件汇总 | 每条件一行：密度调整、细胞悬液、每孔细胞、宿主培养基、总 DNA/PEI、最终体积、告警 |
| 质粒明细 | 每条件-质粒一行：实际 DNA、母液体积、建议配制量、稀释倍数等（中文表头） |

## 9. 测试

新功能相关测试：

- 核心：长表 CSV 聚合共转染、条件字段冲突/缺列/质粒重复拒绝、实测密度稀释/浓缩、
  不调整时按实测密度重算 DNA、按每 10⁶ 细胞的实际 DNA、方案合计与告警、
  方案落库/更新/标记记录、CSV/XLSX 导出、7 条件自动分 2 页每页 6 框；
- HTTP：方案创建/列表/详情/计数更新/导出/模板、Web 页面、上传 CSV 导入、
  错误回显、方案保存为转染记录（含输出批次与谱系、重复保存/锁定）、
  页面表单保存；
- 客户端：从转染视图打开方案页面。

当前完整测试：核心 172、HTTP 226、客户端 195，共 **593 项**，全部通过。

## 10. 后续

- 每个质粒独立的稀释管/稀释比例（目前共用 DNA 管）；
- 板布局图与孔位级分组；多组细胞悬液/多细胞系方案；
- xlsx 导入（目前 CSV）；跨方案效率趋势与统计；
- 操作表模板可配置（目前固定 2×3、每页 6 框）。

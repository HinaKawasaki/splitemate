# 细胞用途 → 目标密度（算法接缝）

> 状态：**页面与接口已就绪，算法待接入**。
> 算法由项目所有者实现；本文只约定输入、输出和单位，避免前后端各写一套。
> 需要逐字段的 Python/JSON 类型和前端展示映射时，看 [density-api.md](density-api.md)。

## 1. 为什么单独一个模块

同一个细胞系在不同用途下目标密度不同：

- HEK293「扩增」和「转染」不是同一个 C2；
- 细胞系一多，原来的全局「星期 → C2」表无法表达；
- 目标密度应当由「对数生长期密度范围 + 下次取样期望密度 + 间隔」推导，
  而不是继续往 `process_config` 里加 key。

这一版先做**纯计算器**：不写数据库、不改传代记录，算完可以选择「填入传代 C2」。

## 2. 页面在哪

Flet 客户端左侧导航新增 **「密度规划」**：

1. 左侧导航 → 密度规划；
2. 填细胞系、用途、对数期密度下限/上限、下次取样期望密度、间隔；
3. 点「计算目标密度」；
4. 算法接入后，结果里出现「填入传代 C2」，点了会带回传代页的 C2 输入框。

算法未接入时，页面显示 **「算法待接入」**，同时把服务端已校验的输入回显出来，
用来确认字段、单位、网络链路都是通的。

## 3. 算法写在哪

只有一个函数：

```python
# server/density.py
def compute_target_density(inputs: dict) -> dict:
    ...
```

`inputs` 已经过 `normalize_inputs()` 校验与单位归一化，可以直接用；
返回值至少包含 `target_density`。其余字段可缺省，界面会按有值的显示。

### 输入（`inputs`）

| 字段 | 类型 | 单位 | 必填 | 说明 |
|---|---|---|---|---|
| `cell_line` | str | — | 否 | 细胞系代号，如 `HEK293` |
| `use_case` | str | — | 否 | 用途，如 `扩增` / `转染` |
| `log_phase_low` | float | ×10⁶ cells/mL | 是 | 对数生长期密度下限 |
| `log_phase_high` | float | ×10⁶ cells/mL | 是 | 对数生长期密度上限，必须大于下限 |
| `expected_density` | float | ×10⁶ cells/mL | 是 | 下次取样时期望达到的密度 |
| `hours_until_sampling` | float | 小时 | 是* | 距下次取样的时间 |
| `interval_days` | float | 天 | 是* | 与 `hours_until_sampling` 二选一，服务端会换算成小时 |
| `current_density` | float \| None | ×10⁶ cells/mL | 否 | 本次实测密度，用来算 split ratio / V1 |
| `target_volume_ml` | float \| None | mL | 否 | 目标体积，用来算 V1 / 培养基 |
| `doubling_time_h` | float \| None | 小时 | 否 | 已知的倍增时间；不传则由算法自行决定 |

\* `hours_until_sampling` 与 `interval_days` 必须给且只能给一个。

`inputs` 里还带一个 `warnings` 列表（输入层的提醒，例如期望密度高于对数期上限），
算法可以忽略；最终响应会把它们和算法自己的 `warnings` 合并。

### 输出（返回值）

| 键 | 类型 | 单位 | 说明 |
|---|---|---|---|
| `target_density` | float | ×10⁶ cells/mL | **必填**，本次建议的 C2，必须大于 0 |
| `doubling_time_h` | float | 小时 | 实际采用的 Td，回显/记录用 |
| `fold` | float | — | 本次到下次取样的扩增倍数 |
| `predicted_density` | float | ×10⁶ cells/mL | 预计下次取样密度 |
| `divisions` | float | — | `log2(fold)` |
| `split_ratio` | float | — | `current_density / target_density` |
| `v1` | float | mL | 需要取用的原液体积 |
| `medium` | float | mL | 需要补加的培养基体积 |
| `feasible` | bool | — | V1 是否 ≤ 目标体积 |
| `explain` | str | — | 界面上的一句话说明 |
| `warnings` | list[str] | — | 额外的中文提醒 |

### 参考语义（不是实现）

如果算法用「有效倍增时间」折算，可以参考：

```
fold = 2 ** (hours_until_sampling / doubling_time_h)
target_density = expected_density / fold
split_ratio = current_density / target_density
v1 = target_density * target_volume_ml / current_density
medium = target_volume_ml - v1
```

这只是一个对齐单位的例子，具体用哪种模型、如何从「对数期密度范围」得到 Td、
是否考虑滞后/密度抑制，都由实现者决定。页面不关心内部公式。

## 4. HTTP 接口

```
POST /api/density/plan
Content-Type: application/json
```

请求示例（悬浮、HEK293 转染、间隔 3 天）：

```json
{
  "cell_line": "HEK293",
  "use_case": "转染",
  "log_phase_low": 0.3,
  "log_phase_high": 3.0,
  "expected_density": 2.5,
  "interval_days": 3,
  "current_density": 3.5,
  "target_volume_ml": 50
}
```

算法未接入时（当前状态）：

```http
HTTP/1.1 501 Not Implemented
```

```json
{
  "ok": false,
  "algorithm_ready": false,
  "error": "目标密度算法尚未接入：请在 server/density.py 中实现 compute_target_density()。接口与前端已按约定就绪，无需改动。",
  "inputs": {
    "cell_line": "HEK293",
    "use_case": "转染",
    "log_phase_low": 0.3,
    "log_phase_high": 3.0,
    "expected_density": 2.5,
    "hours_until_sampling": 72.0,
    "current_density": 3.5,
    "target_volume_ml": 50.0,
    "doubling_time_h": null,
    "unit": "×10⁶ cells/mL"
  },
  "warnings": []
}
```

实现后返回 200：

```json
{
  "ok": true,
  "algorithm_ready": true,
  "target_density": 0.39,
  "fold": 6.35,
  "predicted_density": 2.5,
  "split_ratio": 8.97,
  "v1": 5.57,
  "medium": 44.43,
  "feasible": true,
  "inputs": { "...": "归一化后的输入" },
  "warnings": []
}
```

参数不合法时返回 **400**（例如上下限倒序、缺间隔、非数字），
错误信息在 `error` 字段，客户端直接显示。

## 5. 与传代计算的关系

- 本模块**不写库**，也不改 `process_config`；
- 结果通过「填入传代 C2」写进传代页的 `target_density` 输入框，
  后续仍走现有的 `/api/passage/calc` 与 `/api/passage`；
- 每次传代实际用了多少 C2，`count_record` 已经记录；
  等算法稳定后，再把「细胞系 + 用途 + 参数」持久化成
  `cell_line` / `culture_profile` 两张表，接口和页面不需要重做。

## 6. 测试

```bash
python3 tests/run_all.py
```

已覆盖：

- 输入归一化（天 → 小时、上下限倒序、缺间隔）；
- 算法桩抛 `NotImplementedError`；
- 接口在算法未接入时返回 501（而不是 500），并回显输入；
- 客户端密度视图能切换、能提示「算法待接入」、倒序范围会被拦下。

实现算法后，建议补一条「已知输入 → 期望 C2」的单元测试，
防止以后改公式时无意改变结果。

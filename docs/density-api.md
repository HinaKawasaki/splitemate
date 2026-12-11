# 密度规划算法接口文档

> 本文回答两件事：
> 1. 你的 `compute_target_density()` 收到的是什么类型、表示什么；
> 2. 你应该返回什么类型，前端才能接住并显示。
>
> 设计背景和页面行为见 [density-module.md](density-module.md)。

## 0. 一句话

你的函数是 **`dict -> dict`**：

```python
def compute_target_density(inputs: dict) -> dict:
```

- 收到的 `inputs` 是 Flask 已完成校验、单位换算的 **Python dict**；
- 返回一个 **Python dict**，Flask 用 `jsonify` 转成 JSON；
- 前端（Flet）拿到的是 **JSON 对象**，按固定键名读取显示。

你不需要解析 HTTP、不需要处理字符串输入、不需要自己拼 `ok` / `inputs` 这些外层字段。

## 1. 数据流

```
Flet 输入框（字符串）
  └─ client/main.py::_density_payload()          转 float、天→小时
      └─ api_client.plan_density()               JSON POST /api/density/plan
          └─ Flask app.py::density_plan()        读 JSON
              └─ density.normalize_inputs()      校验 + 单位统一 + 补默认
                  └─ 你的 compute_target_density(inputs)   ← 你在这里
                      └─ 返回 dict
                  └─ density.merge_result()      补 inputs / 合并 warnings
              └─ jsonify(...)                    JSON 200
          └─ Flet _render_density_result()       按字段显示
```

关键点：**前端传的是 JSON 数字/字符串；到了你的函数里，必填数值已经是 `float`，可选缺省是 `None`。**
你不需要再 `float()` 一次（做了也无害）。

### HTTP 请求体（前端 → Flask）

```json
POST /api/density/plan
Content-Type: application/json

{
  "cell_line": "HEK293",
  "use_case": "转染",
  "log_phase_low": 0.3,
  "log_phase_high": 3.0,
  "expected_density": 2.5,
  "hours_until_sampling": 72,
  "current_density": 3.5,
  "target_volume_ml": 50
}
```

- `hours_until_sampling` 与 `interval_days` 二选一，只能给一个；
  给 `interval_days` 时服务端会自动乘 24 换成小时。
- 数字可以是 JSON number，也可以是数字字符串（`"0.3"`），服务端会统一转成 `float`；
  但推荐直接传 number。
- 可选字段（`current_density` / `target_volume_ml` / `doubling_time_h`）
  可以省略、传 `null`，或传空字符串，归一化后都是 `None`。
- 必填字段缺失、上下限倒序、非数字、≤0 都会在进入你的函数之前返回 400。

## 2. 函数签名

```python
# server/density.py
def compute_target_density(inputs: dict) -> dict:
    ...
```

最小实现（只返回 C2 也能跑）：

```python
def compute_target_density(inputs: dict) -> dict:
    fold = 2 ** (inputs["hours_until_sampling"] / inputs["doubling_time_h"])
    return {"target_density": inputs["expected_density"] / fold}
```

返回 `dict` 是硬性要求；返回 `tuple`、dataclass、`None` 都会让接口返回 400。

## 3. 输入：你的函数收到的 `inputs`

类型：`dict`。所有密度是 **×10⁶ cells/mL**，时间是 **小时**，体积是 **mL**。

| 键 | Python 类型 | 含义 | 单位 | 必填 | 示例 |
|---|---|---|---|---|---|
| `cell_line` | `str` | 细胞系代号；可能为空串 | — | 否 | `"HEK293"` |
| `use_case` | `str` | 用途（扩增/转染/自定义）；可能为空串 | — | 否 | `"转染"` |
| `log_phase_low` | `float` | 对数生长期密度下限 | ×10⁶ cells/mL | 是 | `0.3` |
| `log_phase_high` | `float` | 对数生长期密度上限，必须 > low | ×10⁶ cells/mL | 是 | `3.0` |
| `expected_density` | `float` | 下次取样期望达到的密度 | ×10⁶ cells/mL | 是 | `2.5` |
| `hours_until_sampling` | `float` | 距下次取样时间 | 小时 | 是 | `72.0` |
| `current_density` | `float \| None` | 本次实测密度 | ×10⁶ cells/mL | 否 | `3.5` 或 `None` |
| `target_volume_ml` | `float \| None` | 目标体积 | mL | 否 | `50.0` 或 `None` |
| `doubling_time_h` | `float \| None` | 已知倍增时间 | 小时 | 否 | `27.0` 或 `None` |
| `unit` | `str` | 密度单位说明，恒为 `"×10⁶ cells/mL"` | — | 系统给 | — |
| `warnings` | `list[str]` | 服务端输入层提醒，可忽略 | — | 系统给，可能为空 | `["本次实测密度 …"]` |

说明：

- `interval_days` 只在 HTTP 层接收，进来前已换算成 `hours_until_sampling`；你的函数**看不到** `interval_days`。
- `purpose` 是 HTTP 层的 `use_case` 别名；归一化后只剩 `use_case`。
- 可选字段没填时是 `None`，不是 `0`、不是 `""`。请用 `is None` 判断。
- `warnings` 是输入层的提醒（例如实测密度高于对数期上限），不是错误；可以忽略，也可以参考。

示例：前端填了 HEK293 / 转染 / 0.3–3.0 / 期望 2.5 / 3 天 / 实测 3.5 / V2 50，
你的函数实际收到：

```python
{
    "cell_line": "HEK293",
    "use_case": "转染",
    "log_phase_low": 0.3,
    "log_phase_high": 3.0,
    "expected_density": 2.5,
    "hours_until_sampling": 72.0,
    "current_density": 3.5,
    "target_volume_ml": 50.0,
    "doubling_time_h": None,
    "unit": "×10⁶ cells/mL",
    "warnings": [
        "本次实测密度 3.5 高于对数期上限 3，建议先确认是否已经进入平台期"
    ],
}
```

## 4. 返回值：你的函数应该返回什么

类型：`dict`。值必须是 **JSON 可序列化的 Python 内建类型**：
`float`、`int`、`str`、`bool`、`list`、`None`。

| 键 | 类型 | 含义 | 单位 | 必填 | 前端是否显示 |
|---|---|---|---|---|---|
| `target_density` | `float` | 本次建议的目标接种密度 C2，必须 > 0 | ×10⁶ cells/mL | **是** | 是（标题） |
| `fold` | `float` | 本次到下次取样的扩增倍数 | — | 否 | 是 |
| `predicted_density` | `float` | 预计下次取样密度 | ×10⁶ cells/mL | 否 | 是 |
| `divisions` | `float` | 期间分裂次数（`log2(fold)`） | — | 否 | 是 |
| `split_ratio` | `float` | `current_density / target_density` | — | 否 | 是 |
| `v1` | `float` | 需要取用的原液体积 | mL | 否 | 是 |
| `medium` | `float` | 需要补加的培养基体积 | mL | 否 | 是 |
| `feasible` | `bool` | 配方是否可行；`False` 时前端显示红色警告 | — | 否 | 是（仅 False） |
| `explain` | `str` | 一句话说明 | — | 否 | 是（斜体） |
| `warnings` | `list[str]` | 算法自己的提醒，会与输入层提醒合并 | — | 否 | 是（橙色） |

**最小返回**：

```python
{"target_density": 0.39}
```

页面只显示「建议目标密度 C2 = 0.39 ×10⁶ cells/mL」，其他行不出现，不会报错。

**完整返回示例**：

```python
{
    "target_density": 0.39,
    "fold": 6.35,
    "predicted_density": 2.5,
    "divisions": 2.67,
    "split_ratio": 8.97,
    "v1": 5.57,
    "medium": 44.43,
    "feasible": True,
    "explain": "按 27 h 有效倍增时间、3 天间隔推算",
    "warnings": [],
}
```

前端最终看到的 JSON（`ok` / `algorithm_ready` / `inputs` / `warnings` 是后端加的）：

```json
{
  "ok": true,
  "algorithm_ready": true,
  "target_density": 0.39,
  "fold": 6.35,
  "predicted_density": 2.5,
  "divisions": 2.67,
  "split_ratio": 8.97,
  "v1": 5.57,
  "medium": 44.43,
  "feasible": true,
  "explain": "按 27 h 有效倍增时间、3 天间隔推算",
  "inputs": { "...": "归一化后的输入，不含 warnings" },
  "warnings": []
}
```

## 5. 前端如何接收和显示

Flet 页面（`client/main.py::_render_density_result`）拿到的是 **JSON 对象**
（Python 里是 `dict`），按固定键名读取：

| 返回键 | 页面显示 |
|---|---|
| `target_density` | 建议目标密度 C2 = … ×10⁶ cells/mL |
| `fold` | 扩增倍数：… |
| `predicted_density` | 预计下次取样密度：… ×10⁶ cells/mL |
| `divisions` | 分裂次数：… |
| `split_ratio` | split ratio：… |
| `v1` | 原液 V1：… mL |
| `medium` | 补加培养基：… mL |
| `feasible == false` | ⚠ 该配方无解：V1 超过目标体积 |
| `warnings` | ⚠ …（橙色逐条） |
| `explain` | 斜体说明 |

**额外键会被原样传到前端，但当前页面不会显示。**
如果要新增一个展示字段（比如 `lag_h`），需要同时改两处：

1. `server/density.py` 返回它（`merge_result` 会透传，不用改）；
2. `client/main.py::_render_density_result` 加一行显示，并在这份文档里补字段说明。

## 6. 类型与序列化注意

- **不要返回 `numpy.float64` / `numpy.int64`**：Flask 的 JSON 编码器不认识它们，会 500。
  用 `float(...)`、`int(...)`、`.item()` 或 `.tolist()` 转成内建类型。
- **不要返回 `Decimal`**：先转 `float`。
- **不要返回 `datetime`**：用 ISO 字符串。
- **不要返回 `NaN` / `Infinity`**：`target_density` 会被后端拒绝（非有限数 → 400）；
  其他字段发出去也不是合法 JSON，前端可能显示异常。算不出来就返回 `None` 或省略该键。
- **`target_density` 必须是数字且 > 0**；返回字符串 `"0.39"` 后端会尝试转 float，但建议直接给 float。
- **`warnings` 必须是 `list[str]`**：当前实现是 `[str(item) for item in algo_warnings]`，
  传单个字符串会被拆成一个个字符。务必用列表。

## 7. 错误与状态码

| 情况 | 状态码 | 前端表现 |
|---|---|---|
| 输入不合法（缺字段、上下限倒序、非数字、≤0） | 400 | 状态栏红字，显示 `error` |
| 返回非 dict / 缺 `target_density` / `target_density ≤ 0` / 非数字 | 400 | 状态栏红字 |
| 函数抛 `NotImplementedError` | 501 | 结果区「算法待接入」 |
| 函数抛其他异常（`ZeroDivisionError` 等） | 500 | 状态栏「计算失败：服务端内部错误…」 |
| 正常返回 | 200 | 结果区显示 |

建议：

- **能算但结果可疑** → 不要抛异常，返回结果 + `warnings` / `feasible: False`；
- **参数组合根本没法算**（例如 Td 和间隔都缺、锚点缺失）→ `raise ValueError("……")`，
  会变成 400，前端能看懂；
- **不要在生产代码里抛 `NotImplementedError`**，它会被当成「算法没接入」；
  未实现的分支用 `ValueError` 或 `warnings`。

## 8. 参考实现骨架

```python
def compute_target_density(inputs: dict) -> dict:
    td = inputs.get("doubling_time_h")
    hours = inputs["hours_until_sampling"]
    expected = inputs["expected_density"]

    # 这里换成你的算法：从对数期范围推 Td、考虑滞后/密度抑制等
    if td is None:
        raise ValueError("缺少倍增时间 doubling_time_h，无法推算")

    fold = 2 ** (hours / td)
    target = expected / fold

    result = {
        "target_density": float(target),
        "fold": float(fold),
        "predicted_density": float(expected),
        "explain": f"按 {td:g} h 倍增时间、{hours:g} h 间隔推算",
    }

    current = inputs.get("current_density")
    volume = inputs.get("target_volume_ml")
    if current is not None and volume is not None:
        v1 = target * volume / current
        result.update(
            split_ratio=float(current / target),
            v1=float(v1),
            medium=float(volume - v1),
            feasible=bool(v1 <= volume),
        )
    return result
```

注意：骨架里的 `explain` 会显示；`doubling_time_h` 没有放进返回值，因为前端不展示它。
如果希望页面显示「实际采用的 Td」，在 `_render_density_result` 加一行即可。

## 9. 测试建议

实现后至少补一条「已知输入 → 期望 C2」的单元测试，防止以后改公式时无意改变结果。
可以放在 `tests/test_core.py` 里，参考现有的「算法结果被合并」用例。

现有测试已经覆盖：

- 输入校验与天 → 小时换算；
- 算法桩抛 `NotImplementedError` → 501；
- 返回结果合并、告警拼接；
- 客户端「填入传代 C2」。

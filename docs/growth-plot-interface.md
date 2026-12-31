# 生长曲线绘图接口（matplotlib 实现接缝）

> 状态：接口已定义，绘图代码由项目所有者实现。
> 生长实验的数据模型见 [growth-experiment.md](growth-experiment.md)。

## 1. 待实现的函数

文件：`server/growth_plot.py`

```python
PLOT_AVAILABLE = False   # 实现完成后改成 True

def render_growth_plot(series: dict, *, scale: str = "linear") -> bytes:
    """返回一张 PNG 的完整字节（以 \\x89PNG 开头）。"""
    raise NotImplementedError("生长曲线绘图尚未实现")
```

- 输入 `series` 是下节结构的 **Python dict**（不是 JSON 字符串）；
- `scale` 只会是 `"linear"` 或 `"log"`；
- 返回值必须是 **PNG 字节**（`bytes`/`bytearray`），`len` 至少 8 且前 8 字节为
  `\x89PNG\r\n\x1a\n`；
- 不得返回文件路径、Figure 或 BytesIO；Flask 接口会直接将其作为响应体。

## 2. 输入 `series` 结构

`GET /api/growth/experiments/<id>/series` 返回的 JSON 与传给绘图函数的对象一致
（绘图接口已经按 `include_warning` / `include_error` 过滤过点）。

```json
{
  "experiment": {
    "experiment_id": 1,
    "name": "CHO 生长对比 202612",
    "cell_line": "CELL_LINE_X",
    "started_at": "2026-12-19T09:00:00",
    "planned_days": 21,
    "status": "ACTIVE",
    "note": ""
  },
  "started_at": "2026-12-19T09:00:00",
  "arms": [
    {"arm_id": 1, "batch_id": "CELL_LINE_X-P6-20261219-01", "condition": "对照组", "note": ""},
    {"arm_id": 2, "batch_id": "CELL_LINE_X-P6-20261219-02", "condition": "低血清", "note": ""}
  ],
  "points": [
    {
      "measurement_id": 1,
      "arm_id": 1,
      "batch_id": "CELL_LINE_X-P6-20261219-01",
      "condition": "对照组",
      "measured_at": "2026-12-20T09:30:00",
      "elapsed_hours": 24.5,
      "elapsed_days": 1.0208,
      "avg_density": 0.42,
      "rd": 0.034,
      "cv": 0.041,
      "n": 3,
      "verdict": "NORMAL",
      "raw_counts": [0.41, 0.43, 0.42],
      "note": ""
    }
  ]
}
```

字段说明：

| 字段 | 说明 |
|---|---|
| `experiment` | 实验元数据 |
| `arms` | 瓶/重复列表；`condition` 是分组标签，多瓶可同条件 |
| `points[].arm_id` | 属于哪一瓶 |
| `points[].measured_at` | 测量时间（ISO 本地时间） |
| `points[].elapsed_hours` / `elapsed_days` | 相对 `experiment.started_at` 的经过时间 |
| `points[].avg_density` | 该瓶该时间点的平均密度（×10⁶ cells/mL） |
| `points[].rd` / `cv` / `n` | 当次计数可靠度指标 |
| `points[].verdict` | `NORMAL` / `WARNING` / `ERROR` |
| `points[].raw_counts` | 原始计数 |

- 同一天可以有多条点（实验允许一天多次计数），绘图时按 `measured_at` 排序；
- 如需按条件汇总（均值 ± SD），可使用 `condition` 分组；本项目不提供统计聚合。
- 如果某瓶的某些点被过滤掉，`arms` 仍会完整返回，避免图例突然缺少分组。

## 3. HTTP 入口

`GET /api/growth/experiments/<id>/plot.png`

查询参数：

| 参数 | 取值 | 说明 |
|---|---|---|
| `scale` | `linear`（默认）/ `log` | 纵轴线性或对数 |
| `include_warning` | `1`（默认）/ `0` | 是否包含 Warning 点 |
| `include_error` | `1`（默认）/ `0` | 是否包含 Error 点 |

- 服务端按上面参数过滤 `points` 后调用 `render_growth_plot(series, scale=scale)`；
- 返回 `image/png`；
- 若 `PLOT_AVAILABLE=False`，接口返回 **501 JSON**，客户端显示
  「绘图接口待接入」，不会把 501 当图片；
- 该接口也会带现有的跨域头，手机/网页版可直接作为 `<img>` 地址使用。

## 4. 最小参考骨架

```python
from __future__ import annotations

import io

PLOT_AVAILABLE = True


def render_growth_plot(series: dict, *, scale: str = "linear") -> bytes:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(8, 4.5), dpi=120)
    arms = {arm["arm_id"]: arm for arm in series["arms"]}
    colors = {}
    for point in series["points"]:
        arm_id = point["arm_id"]
        if arm_id not in colors:
            colors[arm_id] = f"C{len(colors) % 10}"
        # 按 bottle 分组画折线；条件相同的瓶可以自行合并
    # ... 在此实现算法 ...
    if scale == "log":
        ax.set_yscale("log")
    ax.set_xlabel("time since seeding (days)")
    ax.set_ylabel("density (×10⁶ cells/mL)")
    ax.legend()
    buffer = io.BytesIO()
    fig.savefig(buffer, format="png", bbox_inches="tight")
    plt.close(fig)
    return buffer.getvalue()
```

实现注意事项：

- 使用 `matplotlib.use("Agg")`，不得依赖图形界面；
- 返回前 `fig.close()` 或 `plt.close(fig)`，避免长期运行的服务累积图形内存；
- 点按 `arm_id` 分组画线；`condition` 可用于图例/分组着色；
- `verdict` 可用于标记 Warning/Error（接口已按参数过滤，是否额外标记由实现者决定）；
- 至少处理 `series["points"]` 为空的情况（返回一张带标题的空图）；
- 不得将 matplotlib 的默认后端设置为全局配置，以免影响其他模块。

## 5. 打开绘图的开关

实现完成后把 `server/growth_plot.py` 里的 `PLOT_AVAILABLE` 改为 `True`。
客户端会在刷新实验详情时看到 `plot_available: true`，随后显示曲线图片和
「忽略未通过数据」/「对数纵轴」选项。若依赖缺失或实现抛异常，接口返回 500/501，
不会影响生长测量本身的保存与查询。

"""生长曲线绘图接缝（由项目所有者用 matplotlib 实现）。

接口约定见 docs/growth-plot-interface.md：
    series: 见 /api/growth/experiments/<id>/series 的响应
    返回:   完整 PNG 字节（以 \\x89PNG 开头）

实现完成后把 PLOT_AVAILABLE 改为 True。
"""
from __future__ import annotations

PLOT_AVAILABLE = False


def render_growth_plot(series: dict, *, scale: str = "linear") -> bytes:
    """返回一张生长曲线的 PNG 字节。"""
    raise NotImplementedError(
        "生长曲线绘图尚未实现；接口见 docs/growth-plot-interface.md"
    )

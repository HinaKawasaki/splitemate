"""细胞密度统计、可靠度判定、传代配方与标签生成。

设计约定：
  * 本模块**不读数据库**，工艺参数（接种密度、QC 阈值）由调用方传入，
    便于单独测试，也避免和 manage_database 形成循环依赖。
  * 所有硬编码的工艺/设备参数已移出：设备参数见 config.toml，
    工艺参数见数据库 process_config 表。
"""
from __future__ import annotations

import datetime
import math
import random
import string
from pathlib import Path

import PIL.Image as Image
import PIL.ImageDraw
import PIL.ImageFont

VERSION = "0.2.0"

# 仅在调用方没有提供工艺表阈值时使用；正常流程由 process_config 覆盖
DEFAULT_THRESHOLDS = {
    "qc.rd.normal": 0.15,
    "qc.rd.warn": 0.25,
    "qc.cv.normal": 0.15,
    "qc.cv.warn": 0.25,
}


# --------------------------------------------------------------------------
# 日期
# --------------------------------------------------------------------------

def get_day_details(on_date: datetime.date | None = None) -> dict:
    """返回 {'day': date, 'weekday': 1-7}（周一到周日）。"""
    day = on_date or datetime.date.today()
    if isinstance(day, datetime.datetime):
        day = day.date()
    return {"day": day, "weekday": day.isoweekday()}


# --------------------------------------------------------------------------
# 统计
# --------------------------------------------------------------------------

def get_avg(ls) -> float:
    if not ls:
        raise ValueError("计数值为空，无法计算平均值")
    return sum(ls) / len(ls)


def get_rd(ls, avg: float | None = None) -> float:
    """相对偏差（RD）：|xi-avg|/avg 的平均值。"""
    if not ls:
        raise ValueError("计数值为空，无法计算相对偏差")
    avg = get_avg(ls) if avg is None else avg
    if avg == 0:
        raise ValueError("平均值为 0，无法计算相对偏差")
    return sum(abs(i - avg) / avg for i in ls) / len(ls)


def get_cv(ls, avg: float | None = None) -> float:
    """变异系数（CV）：样本标准差 / 平均值。n < 3 时按约定不计算。"""
    if len(ls) < 2:
        raise ValueError("少于 2 个样本无法计算变异系数")
    avg = get_avg(ls) if avg is None else avg
    if avg == 0:
        raise ValueError("平均值为 0，无法计算变异系数")
    variance = sum((i - avg) ** 2 for i in ls) / (len(ls) - 1)
    return math.sqrt(variance) / avg


def reliability_metrics(ls) -> dict:
    """一次性给出判定要用到的全部指标，供接口返回给客户端展示。"""
    metrics: dict = {"n": len(ls)}
    if not ls:
        return metrics
    avg = get_avg(ls)
    metrics.update(
        {
            "avg": avg,
            "min": min(ls),
            "max": max(ls),
            "range": max(ls) - min(ls),
            "rd": get_rd(ls, avg),
            "cv": get_cv(ls, avg) if len(ls) >= 3 else None,
        }
    )
    return metrics


def _as_thresholds(thresholds: dict | None) -> dict:
    result = dict(DEFAULT_THRESHOLDS)
    for key in result:
        if thresholds and thresholds.get(key) not in (None, ""):
            try:
                result[key] = float(thresholds[key])
            except (TypeError, ValueError):
                pass
    if result["qc.rd.normal"] > result["qc.rd.warn"]:
        raise ValueError("QC 阈值设置错误：qc.rd.normal 不能大于 qc.rd.warn")
    if result["qc.cv.normal"] > result["qc.cv.warn"]:
        raise ValueError("QC 阈值设置错误：qc.cv.normal 不能大于 qc.cv.warn")
    return result


def thresholds_from_config(config: dict | None) -> dict:
    """把 process_config 的键值转成判定用阈值，并对非数字值容错。"""
    config = config or {}
    return _as_thresholds({key: config.get(key) for key in DEFAULT_THRESHOLDS})


def analyze_reliability(ls, thresholds: dict | None = None) -> tuple[bool, str]:
    """判定一组计数值是否可用于计算。

    规则（与 docs/explain-1.md 对应）：
      n = 0  → 报错
      n = 1  → 通过，但提示无法比较离散程度
      n = 2  → 只用相对偏差（RD），不计算 CV
      n >= 3 → RD 与 CV 同时满足才通过

    thresholds 使用 process_config 的键名：
      qc.rd.normal / qc.rd.warn / qc.cv.normal / qc.cv.warn
    """
    th = _as_thresholds(thresholds)
    n = len(ls)

    if n == 0:
        return False, "Error: 输入异常（未提供任何计数值）"
    if n == 1:
        return True, "Warning: 仅单个数据，无法比较离散程度"

    metrics = reliability_metrics(ls)
    rd = metrics["rd"]

    if n == 2:
        if rd <= th["qc.rd.normal"]:
            return True, "Normal"
        if rd <= th["qc.rd.warn"]:
            return True, "Warning: 偏差明显，建议补充第三组核对"
        return False, "Error: 偏差严重，建议排查后重测"

    cv = metrics["cv"]
    if rd <= th["qc.rd.normal"] and cv <= th["qc.cv.normal"]:
        return True, "Normal"
    if rd <= th["qc.rd.warn"] and cv <= th["qc.cv.warn"]:
        return True, "Warning: 偏差较明显，建议补测"
    return False, "Error: 偏差过大，建议排查后重测"


# --------------------------------------------------------------------------
# 传代配方：C1 * V1 = C2 * V2
# --------------------------------------------------------------------------

def get_c2(on_date: datetime.date | None = None, config: dict | None = None) -> float:
    """从工艺表取目标接种密度 C2（单位 10^6 cells/mL）。

    优先按星期取 seeding.c2.<1-7>，缺失则回落到 seeding.c2.default。
    旧实现在周二/四/六/日返回 None，会导致后续计算崩溃——这里改为显式报错。
    """
    day = (on_date or datetime.date.today())
    if isinstance(day, datetime.datetime):
        day = day.date()
    cfg = config or {}

    weekday = day.isoweekday()
    raw = cfg.get(f"seeding.c2.{weekday}")
    if raw in (None, ""):
        raw = cfg.get("seeding.c2.default")
    if raw in (None, ""):
        raise ValueError(
            f"工艺表缺少接种密度配置：seeding.c2.{weekday} 或 seeding.c2.default"
            f"（日期 {day.isoformat()}）"
        )
    value = float(raw)
    if not 0 < value < 10:
        raise ValueError(f"接种密度 {value} 超出合理范围 (0, 10)，请检查工艺表")
    return value


def get_v1(avg: float, c2: float, v2: float) -> float:
    """需要取用的原液体积 V1（mL）。"""
    if avg <= 0:
        raise ValueError("平均细胞密度必须大于 0")
    if v2 <= 0:
        raise ValueError("目标体积必须大于 0")
    return c2 * v2 / avg


def get_passage_recipe(avg: float, c2: float, v2: float) -> dict:
    """给定平均密度、目标密度、目标体积，给出完整配方。"""
    v1 = get_v1(avg, c2, v2)
    medium = v2 - v1
    return {
        "avg": avg,
        "c2": c2,
        "v2": v2,
        "v1": v1,                 # 原代细胞培养液（取用的原液体积）
        "medium": medium,         # 需要补加的新鲜培养基体积
        "total": v2,
        "feasible": v1 <= v2,     # V1 超过目标体积时配方无解
    }


# --------------------------------------------------------------------------
# 标签
# --------------------------------------------------------------------------

def mm_to_px(mm: float, dpi: int) -> int:
    return int(round(mm * dpi / 25.4))


def _load_font(path: str | None, size: int):
    if path:
        try:
            return PIL.ImageFont.truetype(path, size)
        except OSError:
            pass
    # 换机器时字体可能不存在，退回内置字体保证还能打出标签
    return PIL.ImageFont.load_default()


def _fit_font(draw, lines: list[str], path: str | None, size: int, max_width: int, min_size: int = 10):
    """在标签可用宽度内，选一个能放下所有行的最大字号。

    真实批次号往往比标签宽，硬裁会把关键信息切掉，所以宁可缩小字号。
    """
    size = max(int(size), min_size)
    for candidate in range(size, min_size - 1, -1):
        font = _load_font(path, candidate)
        if all(draw.textlength(line, font=font) <= max_width for line in lines if line):
            return font
    return _load_font(path, min_size)


def label_lines(content: dict) -> list[str]:
    """标签三行内容：细胞系/代次、批次号、配比。

    单独抽出来，客户端预览和后端绘制用同一套逻辑，避免两边不一致。
    """
    cell_line = str(content.get("cell_line") or "").strip()
    passage = content.get("passage")
    head = f"{cell_line} P{passage}".strip()
    batch_id = str(content.get("batch_id") or "").strip()
    mix_type = str(content.get("mix_type") or "").strip()
    volume = content.get("volume")
    additive = str(content.get("additive") or "").strip()
    recipe = f"{mix_type}={volume} {additive}".strip()
    return [head, batch_id, recipe]


def create_label(content: dict, conf: dict) -> str:
    """按设备配置绘制 1 bit BMP 标签，返回文件路径。

    content: cell_line / passage / batch_id / mix_type / volume / additive
    conf:    config.toml 中的 [label] 段
    """
    dpi = int(conf.get("dpi", 300))
    width = mm_to_px(float(conf.get("width_mm", 20.0)), dpi)
    height = mm_to_px(float(conf.get("height_mm", 10.0)), dpi)
    if width <= 0 or height <= 0:
        raise ValueError("标签尺寸换算后为 0 像素，请检查 DPI 与尺寸设置")

    image = Image.new("1", (width, height), 1)
    draw = PIL.ImageDraw.Draw(image)

    x = int(conf.get("margin_x", 10))
    y = int(conf.get("margin_y", 10))
    line_height = int(conf.get("line_height", 30))
    lines = label_lines(content)
    font = _fit_font(
        draw,
        lines,
        conf.get("font_path"),
        int(conf.get("font_size", 28)),
        max_width=width - 2 * x,
    )
    for index, line in enumerate(lines):
        if line:
            draw.text((x, y + index * line_height), line, fill=0, font=font)

    out_dir = Path(conf.get("out_dir") or "output/labels")
    if not out_dir.is_absolute():
        # 相对路径以项目根目录为基准，不受启动目录影响
        out_dir = Path(__file__).resolve().parent.parent / out_dir
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ValueError(f"标签输出目录不可写：{out_dir}（{exc}）") from exc
    name = "".join(random.choices(string.ascii_letters + string.digits, k=12))
    path = out_dir / f"{name}.bmp"
    image.save(path, format="BMP", dpi=(dpi, dpi))
    return str(path)


# --------------------------------------------------------------------------
# 自测（使用占位数据，不含真实细胞系 / 批次）
# --------------------------------------------------------------------------

if __name__ == "__main__":
    demo_counts = [2.50, 2.60, 2.45, 2.55]
    print(get_day_details()["day"])
    print(f"avg = {get_avg(demo_counts):.3f}")
    print(analyze_reliability(demo_counts))
    print(reliability_metrics(demo_counts))
    print(get_passage_recipe(get_avg(demo_counts), 1.0, 50.0))

    demo_label = {
        "cell_line": "CELL_LINE_X",
        "passage": 0,
        "batch_id": "BATCH-0000",
        "mix_type": "49.0+1.0",
        "volume": 50,
        "additive": "",
    }
    print(create_label(demo_label, {"dpi": 300, "width_mm": 20, "height_mm": 10, "out_dir": "/tmp/SplitMate"}))

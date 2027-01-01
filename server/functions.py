"""细胞密度统计、可靠度判定、传代配方与标签生成。

设计约定：
  * 本模块**不读数据库**，工艺参数（接种密度、QC 阈值）由调用方传入，
    便于单独测试，也避免和 manage_database 形成循环依赖。
  * 所有硬编码的工艺/设备参数已移出：设备参数见 config.toml，
    工艺参数见数据库 process_config 表。
"""
from __future__ import annotations

import datetime
import io
import math
import random
import string
from pathlib import Path

import PIL.Image as Image
import PIL.ImageDraw
import PIL.ImageFont

VERSION = "0.2.0"

WEEKDAY_NAMES = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")

DEFAULT_CI_HALFWIDTH = 0.15


def configured_passage_weekdays(config: dict | None) -> list[int]:
    """返回工艺表中显式配置了 C2 的星期（1=周一 … 7=周日）。"""
    cfg = config or {}
    days = []
    for index in range(1, 8):
        if str(cfg.get(f"seeding.c2.{index}", "") or "").strip():
            days.append(index)
    return days


def next_passage_day(after: datetime.date, config: dict | None) -> datetime.date | None:
    """从某天之后找下一个配置了接种密度的传代日。

    批次是在传代当天生成的，因此严格从次日开始找；这与设置页
    「生效预览：下次传代」使用同一套星期表语义。
    """
    if isinstance(after, datetime.datetime):
        after = after.date()
    for offset in range(1, 8):
        candidate = after + datetime.timedelta(days=offset)
        if str((config or {}).get(f"seeding.c2.{candidate.isoweekday()}", "") or "").strip():
            return candidate
    return None


def due_passages(
    batches: list[dict],
    config: dict | None,
    on_date: datetime.date | None = None,
) -> list[dict]:
    """筛出「今天」需要传代的 ACTIVE 批次。

    只使用已有信息：批次的创建日期 + 工艺表中的 C2 星期。没有配置任何
    C2 星期时返回空列表，不制造一个武断的默认间隔；只显示传代日恰好是
    今天的批次，避免历史未处理批次把提醒变成一张永久清单。
    """
    today = on_date or datetime.date.today()
    if isinstance(today, datetime.datetime):
        today = today.date()
    schedule = configured_passage_weekdays(config)
    if not schedule:
        return []

    due: list[dict] = []
    for batch in batches:
        if str(batch.get("status") or "").upper() != "ACTIVE":
            continue
        raw_created = str(batch.get("created_at") or "")[:10]
        try:
            created = datetime.date.fromisoformat(raw_created)
        except ValueError:
            continue
        due_date = next_passage_day(created, config)
        if due_date is None or due_date != today:
            continue
        item = dict(batch)
        item.update(
            {
                "due_date": due_date.isoformat(),
                "age_days": max(0, (today - created).days),
                "overdue_days": 0,
            }
        )
        due.append(item)
    due.sort(key=lambda item: (item["due_date"], item.get("batch_id") or ""))
    return due

# 双侧 95% t 分位表（df=1..30）。df>30 用近似式，精度足够给实验员看。
_T_CRIT_95 = {
    1: 12.706, 2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571,
    6: 2.447, 7: 2.365, 8: 2.306, 9: 2.262, 10: 2.228,
    11: 2.201, 12: 2.179, 13: 2.160, 14: 2.145, 15: 2.131,
    16: 2.120, 17: 2.110, 18: 2.101, 19: 2.093, 20: 2.086,
    21: 2.080, 22: 2.074, 23: 2.069, 24: 2.064, 25: 2.060,
    26: 2.056, 27: 2.052, 28: 2.048, 29: 2.045, 30: 2.042,
}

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


def _t_critical_95(degrees: int) -> float:
    degrees = max(1, int(degrees))
    if degrees in _T_CRIT_95:
        return _T_CRIT_95[degrees]
    # 30 以上 t 分位缓慢逼近 1.96；这个近似在 df 31..1000 误差小于 0.01
    return 1.96 + 2.4 / degrees


def confidence_interval_95(ls) -> dict:
    """均值的 95% 置信区间（t 分布，按样本标准差）。"""
    n = len(ls)
    if n == 0:
        return {
            "n": 0, "avg": None, "sd": None, "se": None, "t": None,
            "half_width": None, "relative_half_width": None,
            "ci_low": None, "ci_high": None,
        }
    avg = get_avg(ls)
    if n < 2:
        return {
            "n": n, "avg": avg, "sd": None, "se": None, "t": None,
            "half_width": None, "relative_half_width": None,
            "ci_low": None, "ci_high": None,
        }
    variance = sum((value - avg) ** 2 for value in ls) / (n - 1)
    sd = math.sqrt(variance)
    se = sd / math.sqrt(n)
    t_value = _t_critical_95(n - 1)
    half_width = t_value * se
    return {
        "n": n,
        "avg": avg,
        "sd": sd,
        "se": se,
        "t": t_value,
        "half_width": half_width,
        "relative_half_width": half_width / avg if avg else None,
        "ci_low": avg - half_width,
        "ci_high": avg + half_width,
    }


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


def stat_ci_halfwidth_from_config(config: dict | None) -> float:
    """统计复核的「均值 95% 置信区间相对半宽」上限。"""
    raw = (config or {}).get("qc.ci.halfwidth")
    if raw in (None, ""):
        return DEFAULT_CI_HALFWIDTH
    try:
        value = float(raw)
    except (TypeError, ValueError):
        raise ValueError(f"qc.ci.halfwidth 必须是数字：{raw!r}") from None
    if not 0 < value <= 1:
        raise ValueError(f"qc.ci.halfwidth 必须在 (0, 1] 内：{value}")
    return value


def reliability_level(ok: bool, message: str) -> str:
    """把 (ok, message) 归一成 normal / warning / error。"""
    if not ok:
        return "error"
    if str(message or "").strip().lower().startswith("warning"):
        return "warning"
    return "normal"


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


def statistical_review(
    ls,
    thresholds: dict | None = None,
    ci_halfwidth: float = DEFAULT_CI_HALFWIDTH,
) -> dict:
    """多组未通过尝试合并后的双判据复核。

    判据 A：合并均值的 95% 置信区间相对半宽 <= ci_halfwidth。
    判据 B：现有 RD/CV 校验（normal / warning / error）。

    合并结论：
      * 两项都正常 → normal
      * 两项都严重不过（A 不通过，B 为 error）→ error
      * 其余（只差一项，或任一项只是 warning）→ warning
    """
    ok, message = analyze_reliability(ls, thresholds)
    dispersion_level = reliability_level(ok, message)
    ci = confidence_interval_95(ls)
    relative = ci.get("relative_half_width")
    ci_ok = relative is not None and relative <= float(ci_halfwidth)
    if ci_ok and dispersion_level == "normal":
        level = "normal"
    elif (not ci_ok) and dispersion_level == "error":
        level = "error"
    else:
        level = "warning"
    return {
        "level": level,
        "ci_ok": bool(ci_ok),
        "ci_halfwidth": float(ci_halfwidth),
        "ci": ci,
        "dispersion": {
            "level": dispersion_level,
            "ok": bool(ok),
            "message": message,
        },
        "metrics": reliability_metrics(ls),
        "thresholds": _as_thresholds(thresholds),
    }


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


def config_preview(
    config: dict | None,
    on_date: datetime.date | None = None,
    label_conf: dict | None = None,
) -> dict:
    """生成「保存后下次传代将使用什么」的生效预览（不写库）。

    语义：
      * 从生效日（或今天）起往后看 7 天，取第一个显式配置了
        ``seeding.c2.<星期>`` 的日子作为「下次传代」；
      * 7 天内都没有显式配置时，退回生效日当天并注明「按默认值」；
      * C2 与真实计算走同一个 :func:`get_c2`，避免预览和算出来的不一致；
      * 标签尺寸/DPI 来自设备层 config.toml，不在 process_config 里。
    """
    day = on_date or datetime.date.today()
    if isinstance(day, datetime.datetime):
        day = day.date()
    cfg = config or {}

    passage_day = None
    source = "seeding.c2.default"
    from_default = False
    for offset in range(7):
        candidate = day + datetime.timedelta(days=offset)
        key = f"seeding.c2.{candidate.isoweekday()}"
        if str(cfg.get(key, "") or "").strip():
            passage_day = candidate
            source = key
            break
    if passage_day is None:
        passage_day = day
        from_default = True

    warning = None
    c2 = None
    try:
        c2 = get_c2(passage_day, cfg)
    except ValueError as exc:
        warning = str(exc)

    label_conf = label_conf or {}
    try:
        width_mm = float(label_conf.get("width_mm", 20.0))
        height_mm = float(label_conf.get("height_mm", 10.0))
    except (TypeError, ValueError):
        width_mm, height_mm = 20.0, 10.0
    try:
        dpi = int(label_conf.get("dpi", 300))
    except (TypeError, ValueError):
        dpi = 300
    try:
        font_size = int(label_conf.get("font_size", 28))
    except (TypeError, ValueError):
        font_size = 28

    weekday = passage_day.isoweekday()
    weekday_label = WEEKDAY_NAMES[weekday - 1]
    if c2 is None:
        text = (
            f"生效预览：未能确定 {passage_day.isoformat()}（{weekday_label}）的 C2："
            f"{warning or '缺少接种密度配置'}"
        )
    else:
        suffix = "（按默认值）" if from_default else ""
        text = (
            f"生效预览：下次传代 {passage_day.isoformat()}（{weekday_label}）"
            f"将使用 C2={c2:g} ×10⁶ cells/mL{suffix}；"
            f"标签 {width_mm:g}×{height_mm:g} mm @ {dpi} dpi"
        )

    return {
        "date": passage_day.isoformat(),
        "weekday": weekday,
        "weekday_label": weekday_label,
        "c2": c2,
        "c2_source": source,
        "from_default": from_default,
        "label": {
            "width_mm": width_mm,
            "height_mm": height_mm,
            "dpi": dpi,
            "font_size": font_size,
        },
        "text": text,
        "warning": warning,
    }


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


def _label_image(lines: list[str], conf: dict):
    """按设备配置把若干行文字画成 1 bit 标签图。"""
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
    return image


def label_bmp(lines: list[str], conf: dict) -> bytes:
    """把若干行文字画成 BMP 字节串（用于按需下载，不落盘）。"""
    image = _label_image(lines, conf)
    dpi = int(conf.get("dpi", 300))
    buffer = io.BytesIO()
    image.save(buffer, format="BMP", dpi=(dpi, dpi))
    return buffer.getvalue()


def create_label(content: dict, conf: dict) -> str:
    """按设备配置绘制 1 bit BMP 标签，返回文件路径。

    content: cell_line / passage / batch_id / mix_type / volume / additive
    conf:    config.toml 中的 [label] 段
    """
    dpi = int(conf.get("dpi", 300))
    image = _label_image(label_lines(content), conf)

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

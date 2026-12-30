"""DNA/PEI 转染用量计算：输入、单位换算与配方。

为什么单独一个模块
------------------
传代计算解决的是「取多少原液、补多少培养基」，转染需要解决的是
「多少 µg DNA、取多少 µL DNA 母液、取多少 µL PEI 母液、补多少稀释液」。
两者单位不同、比例来源不同，混在 ``functions.py`` 里会让后面的配方越来越难读。
本模块只算不写库，也不生成标签；后续如果把结果接入 ``TRANSFECT`` 动作，
直接复用这里的配方即可。

单位约定
--------
* DNA 质量：µg；DNA 母液：µg/µL；
* PEI 母液：mg/mL。注意 1 mg/mL = 1 µg/µL，所以
  ``PEI 体积 (µL) = PEI 质量 (µg) / 母液浓度 (mg/mL)``；
* PEI:DNA 比例是**质量比**（PEI µg / DNA µg）。例如 2 表示每 1 µg DNA
  配 2 µg PEI；若 PEI 母液是 1 mg/mL，体积上就是每 1 µL DNA 配 2 µL PEI
  （DNA 母液浓度另算）；
* 复合物体积用 mL，含义由 ``complex_volume_mode`` 决定：
  - ``final``（默认）：每孔混合后的**最终总体积**，已包含 DNA 与 PEI 本身体积；
  - ``per_tube``：DNA 管和 PEI 管**各加**的稀释液体积。
  - ``per_tube_final``：DNA 管和 PEI 管**各自达到的最终体积**（含母液），
    两管混合后总复合物体积为两倍；例如 0.5 mL 即每管最终 500 µL、混合后 1 mL。
  三种口径的最终体积都在返回值里显式给出（``final_volume_ul``），
  避免「复合物体积到底含不含母液」的歧义；
* 损耗余量用 %；按孔数等比放大所有组分，0 表示不放大。

移液可行性
----------
按「建议配制」的量检查各组分是否低于移液下限。DNA/PEI 母液总量不足时，
给出 1:N 预稀释建议（工作液浓度、所需体积、建议配制体积与取液量）。
稀释液和每孔加入体积过小时只告警，给出调整方向，不擅自改配方。

板型预设
--------
``PLATE_PRESETS`` 只是常用板型的示例配方（6/12/24/96 孔板、10 cm 皿、T25/T75），
通过接口显式传 ``preset`` 才会生效；显式输入字段仍然优先，其余字段回落到
当天生效的 SOP 默认值。实验室应当在自己 SOP 里核对预设值。

配置键与 API 字段的对应关系见 ``CONFIG_KEY_TO_FIELD``。配置值由
``process_config`` 按 ``effective_from`` 管理，默认值只是示例，实验室应在
``/settings`` 页面改成自己的 SOP。
"""
from __future__ import annotations

import math

# 复合物体积口径：最终总体积（含母液） / 每管稀释液体积 / 每管最终体积（含母液）。
COMPLEX_VOLUME_MODES = ("final", "per_tube", "per_tube_final")

# 常用板型示例配方；只在请求显式给定 preset 时使用。
PLATE_PRESETS = {
    "6well": {
        "name": "6 孔板",
        "vessel_label": "6 孔板",
        "dna_ug_per_vessel": 2.0,
        "complex_volume_ml": 0.2,
    },
    "12well": {
        "name": "12 孔板",
        "vessel_label": "12 孔板",
        "dna_ug_per_vessel": 1.0,
        "complex_volume_ml": 0.1,
    },
    "24well": {
        "name": "24 孔板",
        "vessel_label": "24 孔板",
        "dna_ug_per_vessel": 0.5,
        "complex_volume_ml": 0.1,
    },
    "96well": {
        "name": "96 孔板",
        "vessel_label": "96 孔板",
        "dna_ug_per_vessel": 0.1,
        "complex_volume_ml": 0.02,
    },
    "dish10cm": {
        "name": "10 cm 皿",
        "vessel_label": "10 cm 皿",
        "dna_ug_per_vessel": 10.0,
        "complex_volume_ml": 1.0,
    },
    "t25": {
        "name": "T25 瓶",
        "vessel_label": "T25 瓶",
        "dna_ug_per_vessel": 5.0,
        "complex_volume_ml": 0.5,
    },
    "t75": {
        "name": "T75 瓶",
        "vessel_label": "T75 瓶",
        "dna_ug_per_vessel": 20.0,
        "complex_volume_ml": 1.5,
    },
}

PRESET_FIELDS = ("vessel_label", "dna_ug_per_vessel", "complex_volume_ml")

# 配置默认值（字符串形式，与 process_config 的存储方式一致）。
TRANSFECTION_CONFIG_DEFAULTS = {
    "transfection.vessel_label": "6 孔板",
    "transfection.dna_ug_per_vessel": "2.0",
    "transfection.dna_stock_ug_per_ul": "1.0",
    "transfection.pei_stock_mg_per_ml": "1.0",
    "transfection.pei_dna_mass_ratio": "2.0",
    "transfection.complex_volume_ml": "0.2",
    "transfection.complex_volume_mode": "final",
    "transfection.dna_diluent_share_percent": "50",
    "transfection.min_pipette_volume_ul": "1.0",
    "transfection.overage_percent": "0",
}

CONFIG_KEY_TO_FIELD = {
    "transfection.vessel_label": "vessel_label",
    "transfection.dna_ug_per_vessel": "dna_ug_per_vessel",
    "transfection.dna_stock_ug_per_ul": "dna_stock_ug_per_ul",
    "transfection.pei_stock_mg_per_ml": "pei_stock_mg_per_ml",
    "transfection.pei_dna_mass_ratio": "pei_dna_mass_ratio",
    "transfection.complex_volume_ml": "complex_volume_ml",
    "transfection.complex_volume_mode": "complex_volume_mode",
    "transfection.dna_diluent_share_percent": "dna_diluent_share_percent",
    "transfection.min_pipette_volume_ul": "min_pipette_volume_ul",
    "transfection.overage_percent": "overage_percent",
}

# 一次计算能接受的字段（分组时逐项覆盖）。
INPUT_FIELDS = (
    "vessel_label",
    "vessels",
    "cells_per_vessel",
    "dna_ug_per_vessel",
    "dna_stock_ug_per_ul",
    "pei_stock_mg_per_ml",
    "pei_dna_mass_ratio",
    "complex_volume_ml",
    "dna_diluent_share_percent",
    "min_pipette_volume_ul",
    "overage_percent",
    "complex_volume_mode",
)

# 分组合计里需要累加的数值字段。
TOTAL_FIELDS = (
    "vessels",
    "dna_ug",
    "dna_volume_ul",
    "pei_ug",
    "pei_volume_ul",
    "complex_volume_ml",
    "final_volume_ul",
    "diluent_volume_ul",
    "tube_a_diluent_ul",
    "tube_b_diluent_ul",
    "tube_a_volume_ul",
    "tube_b_volume_ul",
)


class TransfectionInputError(ValueError):
    """输入不合法；接口层会把它转成 400。"""


def _number(
    value,
    label: str,
    *,
    optional: bool = False,
    minimum: float | None = None,
    maximum: float | None = None,
    exclusive_min: bool = False,
):
    """把输入转成 float；空字符串视为「没填」，而不是 0。"""
    if value is None or (isinstance(value, str) and not value.strip()):
        if optional:
            return None
        raise TransfectionInputError(f"缺少{label}")
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise TransfectionInputError(f"{label}必须是数字：{value!r}") from None
    if not math.isfinite(number):
        raise TransfectionInputError(f"{label}必须是有限数字：{value!r}")
    if minimum is not None:
        if exclusive_min and number <= minimum:
            raise TransfectionInputError(f"{label}必须大于 {minimum:g}")
        if not exclusive_min and number < minimum:
            raise TransfectionInputError(f"{label}不能小于 {minimum:g}")
    if maximum is not None and number > maximum:
        raise TransfectionInputError(f"{label}不能大于 {maximum:g}")
    return number


def _round(value: float, digits: int = 3) -> float:
    return round(float(value), digits)


def _g(value) -> str:
    """把数字格式化成简洁文本，用于告警文案。"""
    return f"{float(value):g}"


def list_presets() -> list[dict]:
    """返回可选板型预设（含 id），供计算器下拉框与接口使用。"""
    return [
        {"id": preset_id, **{key: value for key, value in preset.items()}}
        for preset_id, preset in PLATE_PRESETS.items()
    ]


def preset_values(preset_id) -> dict:
    """取某个板型预设里可覆盖计算的字段；未知 id 抛输入错误。"""
    key = str(preset_id or "").strip()
    if not key:
        return {}
    preset = PLATE_PRESETS.get(key)
    if preset is None:
        raise TransfectionInputError(
            f"未知的板型预设 preset={key!r}；可选：{'、'.join(PLATE_PRESETS)}"
        )
    return {field: preset[field] for field in PRESET_FIELDS if field in preset}


def defaults_from_config(config: dict | None) -> dict:
    """把某天生效的 process_config 转成计算器默认值。

    配置缺失时用示例默认值兜底；格式错误则抛 ``TransfectionInputError``，
    避免静默算出一个看似合理但实际错误的配方。
    """
    config = config or {}
    result: dict = {}
    for config_key, field in CONFIG_KEY_TO_FIELD.items():
        raw = config.get(config_key)
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            raw = TRANSFECTION_CONFIG_DEFAULTS[config_key]
        if field == "vessel_label":
            result[field] = str(raw).strip()
        elif field == "complex_volume_mode":
            mode = str(raw).strip().lower()
            if mode not in COMPLEX_VOLUME_MODES:
                raise TransfectionInputError(
                    "复合物体积口径 complex_volume_mode 只能是 final、per_tube "
                    f"或 per_tube_final：{raw!r}"
                )
            result[field] = mode
        elif field in ("overage_percent", "dna_diluent_share_percent"):
            result[field] = _number(
                raw, f"转染参数 {field}", minimum=0, maximum=100
            )
        elif field == "min_pipette_volume_ul":
            result[field] = _number(
                raw,
                "转染最小移液体积 min_pipette_volume_ul",
                minimum=0,
                maximum=1000,
                exclusive_min=True,
            )
        else:
            result[field] = _number(
                raw, f"转染参数 {field}", minimum=0, exclusive_min=True
            )
    return result


def normalize_inputs(payload: dict | None) -> dict:
    """校验并归一化请求体，返回可以直接计算的输入。

    字段（除特别标注外都是必填）：
        vessel_label               容器/板型，仅展示，可为空
        vessels                    孔/皿数量，默认 1
        cells_per_vessel           每孔细胞数（可选，只用于换算展示）
        dna_ug_per_vessel          每孔 DNA 质量（µg）
        dna_stock_ug_per_ul        DNA 母液浓度（µg/µL）
        pei_stock_mg_per_ml        PEI 母液浓度（mg/mL）
        pei_dna_mass_ratio         PEI:DNA 质量比（PEI µg / DNA µg）
        complex_volume_ml          复合物体积（mL），口径见 complex_volume_mode
        complex_volume_mode        final（最终总体积）/ per_tube（每管稀释液），默认 final
        dna_diluent_share_percent  DNA 管分到的稀释液比例（%），默认 50
        min_pipette_volume_ul      移液下限（µL），默认 1
        overage_percent            损耗余量（%，0–100，默认 0）
    """
    if payload is None:
        payload = {}
    if not isinstance(payload, dict):
        raise TransfectionInputError("请求体必须是 JSON 对象")

    vessel_label = str(payload.get("vessel_label") or "").strip()
    if len(vessel_label) > 80:
        raise TransfectionInputError("容器/板型名称不能超过 80 个字符")

    raw_vessels = payload.get("vessels", 1)
    if raw_vessels is None or (isinstance(raw_vessels, str) and not raw_vessels.strip()):
        vessels = 1
    else:
        vessels_number = _number(
            raw_vessels, "孔/皿数量 vessels", minimum=1, maximum=100000
        )
        if not float(vessels_number).is_integer():
            raise TransfectionInputError("孔/皿数量 vessels 必须是整数")
        vessels = int(vessels_number)

    cells = _number(
        payload.get("cells_per_vessel"),
        "每孔细胞数 cells_per_vessel",
        optional=True,
        minimum=0,
        exclusive_min=True,
    )

    dna_ug_per_vessel = _number(
        payload.get("dna_ug_per_vessel"),
        "每孔 DNA dna_ug_per_vessel",
        minimum=0,
        exclusive_min=True,
    )
    dna_stock = _number(
        payload.get("dna_stock_ug_per_ul"),
        "DNA 母液浓度 dna_stock_ug_per_ul",
        minimum=0,
        exclusive_min=True,
    )
    pei_stock = _number(
        payload.get("pei_stock_mg_per_ml"),
        "PEI 母液浓度 pei_stock_mg_per_ml",
        minimum=0,
        exclusive_min=True,
    )
    pei_ratio = _number(
        payload.get("pei_dna_mass_ratio"),
        "PEI:DNA 质量比 pei_dna_mass_ratio",
        minimum=0,
        exclusive_min=True,
    )
    complex_volume = _number(
        payload.get("complex_volume_ml"),
        "复合物体积 complex_volume_ml",
        minimum=0,
        exclusive_min=True,
    )
    mode = str(payload.get("complex_volume_mode") or "final").strip().lower()
    if mode not in COMPLEX_VOLUME_MODES:
        raise TransfectionInputError(
            "复合物体积口径 complex_volume_mode 只能是 final、per_tube 或 per_tube_final"
        )
    share = _number(
        payload.get("dna_diluent_share_percent"),
        "DNA 管稀释液比例 dna_diluent_share_percent",
        optional=True,
        minimum=0,
        maximum=100,
    )
    min_pipette = _number(
        payload.get("min_pipette_volume_ul"),
        "移液下限 min_pipette_volume_ul",
        optional=True,
        minimum=0,
        maximum=1000,
        exclusive_min=True,
    )
    overage = _number(
        payload.get("overage_percent"),
        "损耗余量 overage_percent",
        optional=True,
        minimum=0,
        maximum=100,
    )

    return {
        "vessel_label": vessel_label,
        "vessels": vessels,
        "cells_per_vessel": cells,
        "dna_ug_per_vessel": dna_ug_per_vessel,
        "dna_stock_ug_per_ul": dna_stock,
        "pei_stock_mg_per_ml": pei_stock,
        "pei_dna_mass_ratio": pei_ratio,
        "complex_volume_ml": complex_volume,
        "complex_volume_mode": mode,
        "dna_diluent_share_percent": share if share is not None else 50.0,
        "min_pipette_volume_ul": min_pipette if min_pipette is not None else 1.0,
        "overage_percent": overage if overage is not None else 0.0,
    }


def _totals(per_vessel: dict, vessels: float) -> dict:
    totals = {"vessels": _round(vessels)}
    for field in TOTAL_FIELDS:
        if field == "vessels":
            continue
        totals[field] = _round(per_vessel.get(field, 0.0) * vessels)
    return totals


def _dilution_advice(
    reagent: str,
    label: str,
    prepared_volume_ul: float,
    stock_concentration: float,
    stock_unit: str,
    min_pipette: float,
    tube_diluent_ul: float = 0.0,
) -> dict | None:
    """移液量不足时给出预稀释建议：1:N 工作液 + 建议配制体积。"""
    if prepared_volume_ul <= 0 or prepared_volume_ul >= min_pipette - 1e-9:
        return None
    factor = max(2, math.ceil(min_pipette / prepared_volume_ul - 1e-9))
    working_needed = prepared_volume_ul * factor
    # 工作液至少够用，且取母液体积不低于移液下限；再向上取到 5 µL 的整数倍。
    prepare = max(working_needed, factor * min_pipette)
    prepare = max(5.0, math.ceil(prepare / 5.0 - 1e-9) * 5.0)
    stock_take = prepare / factor
    diluent = prepare - stock_take
    working_concentration = stock_concentration / factor
    extra_volume = working_needed - prepared_volume_ul
    tube_diluent_after = tube_diluent_ul - extra_volume
    return {
        "reagent": reagent,
        "label": label,
        "prepared_volume_ul": _round(prepared_volume_ul),
        "stock_concentration": _round(stock_concentration),
        "stock_unit": stock_unit,
        "dilution_factor": factor,
        "working_concentration": _round(working_concentration),
        "working_volume_needed_ul": _round(working_needed),
        "prepare_volume_ul": _round(prepare),
        "stock_volume_ul": _round(stock_take),
        "diluent_volume_ul": _round(diluent),
        "extra_volume_ul": _round(extra_volume),
        "tube_diluent_ul": _round(tube_diluent_ul),
        "tube_diluent_after_ul": (
            _round(tube_diluent_after)
            if tube_diluent_after >= -1e-9
            else None
        ),
    }


def compute_recipe(inputs: dict) -> dict:
    """根据归一化输入计算每孔与总量配方。

    公式（全部先按「未加余量」计算每孔用量）：
        DNA 体积 = DNA 质量 / DNA 母液浓度
        PEI 质量 = DNA 质量 × PEI:DNA 质量比
        PEI 体积 = PEI 质量 / PEI 母液浓度(按 mg/mL 与 µg/µL 数值相等)
        final 口径：稀释液 = 复合物体积 - DNA 体积 - PEI 体积
        per_tube 口径：每管稀释液 = 复合物体积，稀释液总量 = 2 × 复合物体积
    总量再按孔数和 (1 + 损耗余量/100) 放大。
    """
    vessels = int(inputs["vessels"])
    overage = float(inputs.get("overage_percent") or 0.0)
    factor = 1.0 + overage / 100.0
    mode = str(inputs.get("complex_volume_mode") or "final")
    share = float(inputs.get("dna_diluent_share_percent") or 0.0)
    min_pipette = float(inputs.get("min_pipette_volume_ul") or 1.0)

    dna_ug = float(inputs["dna_ug_per_vessel"])
    dna_volume = dna_ug / float(inputs["dna_stock_ug_per_ul"])
    pei_ug = dna_ug * float(inputs["pei_dna_mass_ratio"])
    # mg/mL 与 µg/µL 在数值上相等，因此可以直接相除得到 µL
    pei_volume = pei_ug / float(inputs["pei_stock_mg_per_ml"])
    complex_ml = float(inputs["complex_volume_ml"])

    if mode == "per_tube":
        tube_a_diluent = complex_ml * 1000.0
        tube_b_diluent = complex_ml * 1000.0
        diluent_ul = tube_a_diluent + tube_b_diluent
        final_volume_ul = diluent_ul + dna_volume + pei_volume
    elif mode == "per_tube_final":
        tube_volume_ul = complex_ml * 1000.0
        tube_a_diluent = tube_volume_ul - dna_volume
        tube_b_diluent = tube_volume_ul - pei_volume
        if tube_a_diluent < -1e-9 or tube_b_diluent < -1e-9:
            raise TransfectionInputError(
                f"每管最终体积太小：每管 {complex_ml:g} mL"
                f"（{tube_volume_ul:g} µL），不足以容纳 DNA "
                f"{dna_volume:g} µL 或 PEI {pei_volume:g} µL"
            )
        tube_a_diluent = max(0.0, tube_a_diluent)
        tube_b_diluent = max(0.0, tube_b_diluent)
        diluent_ul = tube_a_diluent + tube_b_diluent
        final_volume_ul = tube_volume_ul * 2.0
    else:
        diluent_ul = complex_ml * 1000.0 - dna_volume - pei_volume
        if diluent_ul < -1e-9:
            raise TransfectionInputError(
                f"复合物体积太小：每孔 {complex_ml:g} mL（{complex_ml * 1000:g} µL）"
                f"不足以容纳 DNA {dna_volume:g} µL + PEI {pei_volume:g} µL"
            )
        if diluent_ul < 0:
            diluent_ul = 0.0
        tube_a_diluent = diluent_ul * share / 100.0
        tube_b_diluent = diluent_ul - tube_a_diluent
        final_volume_ul = complex_ml * 1000.0

    per_vessel = {
        "dna_ug": _round(dna_ug),
        "dna_volume_ul": _round(dna_volume),
        "pei_ug": _round(pei_ug),
        "pei_volume_ul": _round(pei_volume),
        "complex_volume_ml": _round(complex_ml),
        "final_volume_ul": _round(final_volume_ul),
        "diluent_volume_ul": _round(diluent_ul),
        "tube_a_diluent_ul": _round(tube_a_diluent),
        "tube_b_diluent_ul": _round(tube_b_diluent),
        "tube_a_volume_ul": _round(dna_volume + tube_a_diluent),
        "tube_b_volume_ul": _round(pei_volume + tube_b_diluent),
    }
    cells = inputs.get("cells_per_vessel")
    if cells:
        per_vessel["cells_per_vessel"] = _round(cells)
        per_vessel["dna_ug_per_million_cells"] = _round(dna_ug / (cells / 1_000_000.0))

    requested = _totals(per_vessel, vessels)
    prepared = _totals(per_vessel, vessels * factor)
    prepared["overage_percent"] = _round(overage)

    warnings: list[str] = []
    advice: list[dict] = []
    if mode == "final" and abs(diluent_ul) < 1e-9:
        warnings.append("复合物体积刚好等于 DNA 与 PEI 体积之和，没有稀释液余量，请确认 SOP")

    # 母液总量低于移液下限：给出 1:N 预稀释建议。
    for reagent, label, volume, concentration, unit, tube_diluent in (
        (
            "dna",
            "DNA",
            prepared.get("dna_volume_ul", 0.0),
            float(inputs["dna_stock_ug_per_ul"]),
            "µg/µL",
            prepared.get("tube_a_diluent_ul", 0.0),
        ),
        (
            "pei",
            "PEI",
            prepared.get("pei_volume_ul", 0.0),
            float(inputs["pei_stock_mg_per_ml"]),
            "mg/mL",
            prepared.get("tube_b_diluent_ul", 0.0),
        ),
    ):
        suggestion = _dilution_advice(
            reagent,
            label,
            volume,
            concentration,
            unit,
            min_pipette,
            tube_diluent,
        )
        if suggestion is None:
            continue
        advice.append(suggestion)
        if suggestion["tube_diluent_after_ul"] is not None:
            adjust_text = (
                f"换用工作液时该管稀释液减少 {_g(suggestion['extra_volume_ul'])} µL"
                f"（{_g(suggestion['tube_diluent_ul'])} → "
                f"{_g(suggestion['tube_diluent_after_ul'])} µL），最终体积不变"
            )
        else:
            adjust_text = (
                f"工作液比母液多带 {_g(suggestion['extra_volume_ul'])} µL，"
                f"超过该管可用稀释液 {_g(suggestion['tube_diluent_ul'])} µL；"
                "请增大复合物体积或提高该管分液比例"
            )
        warnings.append(
            f"{label} 母液总量 {_g(volume)} µL 低于移液下限 {_g(min_pipette)} µL："
            f"可按 1:{suggestion['dilution_factor']} 稀释成 "
            f"{_g(suggestion['working_concentration'])} {unit} 工作液，"
            f"共需 {_g(suggestion['working_volume_needed_ul'])} µL；"
            f"建议配制 {_g(suggestion['prepare_volume_ul'])} µL"
            f"（取 {_g(suggestion['stock_volume_ul'])} µL 母液 + "
            f"{_g(suggestion['diluent_volume_ul'])} µL 稀释液）；"
            f"{adjust_text}"
        )

    # 稀释液 / 每孔加入体积过小只告警，不擅自改配方。
    if 0 < prepared.get("tube_a_diluent_ul", 0.0) < min_pipette - 1e-9:
        warnings.append(
            f"DNA 管稀释液总量 {_g(prepared['tube_a_diluent_ul'])} µL 低于移液下限 "
            f"{_g(min_pipette)} µL；可增大复合物体积、减少孔数或调整分液比例"
        )
    if 0 < prepared.get("tube_b_diluent_ul", 0.0) < min_pipette - 1e-9:
        warnings.append(
            f"PEI 管稀释液总量 {_g(prepared['tube_b_diluent_ul'])} µL 低于移液下限 "
            f"{_g(min_pipette)} µL；可增大复合物体积、减少孔数或调整分液比例"
        )
    if per_vessel["final_volume_ul"] < min_pipette - 1e-9:
        warnings.append(
            f"每孔加入复合物 {_g(per_vessel['final_volume_ul'])} µL 低于移液下限 "
            f"{_g(min_pipette)} µL；请确认板型与复合物体积"
        )

    return {
        "per_vessel": per_vessel,
        "requested": requested,
        "prepared": prepared,
        "units": {
            "dna_ug": "µg",
            "dna_volume_ul": "µL",
            "pei_ug": "µg",
            "pei_volume_ul": "µL",
            "complex_volume_ml": "mL",
            "final_volume_ul": "µL",
            "diluent_volume_ul": "µL",
            "tube_a_diluent_ul": "µL",
            "tube_b_diluent_ul": "µL",
            "tube_a_volume_ul": "µL",
            "tube_b_volume_ul": "µL",
            "dna_ug_per_million_cells": "µg / 10⁶ cells",
        },
        "warnings": warnings,
        "dilution_advice": advice,
    }


def calculate(payload: dict | None) -> dict:
    """归一化 → 计算 → 把输入回显合并进结果。"""
    inputs = normalize_inputs(payload)
    result = compute_recipe(inputs)
    result["inputs"] = dict(inputs)
    return result


def _sum_totals(recipes: list[dict], section: str) -> dict:
    totals: dict = {}
    for field in TOTAL_FIELDS:
        totals[field] = _round(
            sum(float(recipe.get(section, {}).get(field, 0.0)) for recipe in recipes)
        )
    return totals


def calculate_groups(base_payload: dict, groups) -> dict:
    """一板多组：顶层字段作基础，每组只覆盖自己给出的字段。

    顶层 ``base_payload`` 应已合并 SOP 默认值与板型预设；每组可以指定
    ``label`` 以及任意 ``INPUT_FIELDS``。返回每组配方与各组的总量合计。
    """
    if not isinstance(groups, list) or not groups:
        raise TransfectionInputError("groups 必须是非空的数组")
    if len(groups) > 50:
        raise TransfectionInputError("groups 最多 50 组")

    results: list[dict] = []
    for index, group in enumerate(groups):
        if not isinstance(group, dict):
            raise TransfectionInputError(f"第 {index + 1} 组必须是对象")
        unknown = sorted(set(group) - set(INPUT_FIELDS) - {"label", "name"})
        if unknown:
            raise TransfectionInputError(
                f"第 {index + 1} 组包含未知字段：{'、'.join(unknown)}"
            )
        label = str(group.get("label") or group.get("name") or "").strip()
        if not label:
            label = f"组 {index + 1}"
        if len(label) > 80:
            raise TransfectionInputError(f"第 {index + 1} 组名称不能超过 80 个字符")

        merged = dict(base_payload)
        overrides: list[str] = []
        for field in INPUT_FIELDS:
            if field not in group:
                continue
            value = group[field]
            if value is None or (isinstance(value, str) and not value.strip()):
                continue
            merged[field] = value
            overrides.append(field)

        recipe = calculate(merged)
        recipe["label"] = label
        recipe["overrides"] = overrides
        results.append(recipe)

    filtered_warnings = [
        f"{recipe['label']}：{warning}"
        for recipe in results
        for warning in recipe.get("warnings", [])
    ]
    return {
        "groups": results,
        "aggregate": {
            "requested": _sum_totals(results, "requested"),
            "prepared": _sum_totals(results, "prepared"),
        },
        "warnings": filtered_warnings,
        "units": results[0]["units"],
    }


if __name__ == "__main__":  # 手动跑一下，确认单位换算
    demo = {
        "vessel_label": "6 孔板",
        "vessels": 2,
        "cells_per_vessel": 1000000,
        "dna_ug_per_vessel": 2,
        "dna_stock_ug_per_ul": 1,
        "pei_stock_mg_per_ml": 1,
        "pei_dna_mass_ratio": 2,
        "complex_volume_ml": 0.2,
        "overage_percent": 10,
    }
    import json

    print(json.dumps(calculate(demo), ensure_ascii=False, indent=2))

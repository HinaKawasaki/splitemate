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
* 复合物体积用 mL；指每孔用于稀释 DNA 与 PEI 的总体积，**已包含** DNA 与 PEI
  本身的体积；
* 损耗余量用 %；按孔数等比放大所有组分，0 表示不放大。

配置键与 API 字段的对应关系见 ``CONFIG_KEY_TO_FIELD``。配置值由
``process_config`` 按 ``effective_from`` 管理，默认值只是示例，实验室应在
``/settings`` 页面改成自己的 SOP。
"""
from __future__ import annotations

import math

# 配置默认值（字符串形式，与 process_config 的存储方式一致）。
TRANSFECTION_CONFIG_DEFAULTS = {
    "transfection.vessel_label": "6 孔板",
    "transfection.dna_ug_per_vessel": "2.0",
    "transfection.dna_stock_ug_per_ul": "1.0",
    "transfection.pei_stock_mg_per_ml": "1.0",
    "transfection.pei_dna_mass_ratio": "2.0",
    "transfection.complex_volume_ml": "0.2",
    "transfection.overage_percent": "0",
}

CONFIG_KEY_TO_FIELD = {
    "transfection.vessel_label": "vessel_label",
    "transfection.dna_ug_per_vessel": "dna_ug_per_vessel",
    "transfection.dna_stock_ug_per_ul": "dna_stock_ug_per_ul",
    "transfection.pei_stock_mg_per_ml": "pei_stock_mg_per_ml",
    "transfection.pei_dna_mass_ratio": "pei_dna_mass_ratio",
    "transfection.complex_volume_ml": "complex_volume_ml",
    "transfection.overage_percent": "overage_percent",
}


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
        elif field == "overage_percent":
            result[field] = _number(
                raw, "转染损耗余量 overage_percent", minimum=0, maximum=100
            )
        else:
            result[field] = _number(raw, field)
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
        complex_volume_ml          每孔复合物体积（mL，含 DNA/PEI 体积）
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
        "每孔复合物体积 complex_volume_ml",
        minimum=0,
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
        "overage_percent": overage if overage is not None else 0.0,
    }


def _totals(per_vessel: dict, vessels: float) -> dict:
    return {
        "vessels": _round(vessels),
        "dna_ug": _round(per_vessel["dna_ug"] * vessels),
        "dna_volume_ul": _round(per_vessel["dna_volume_ul"] * vessels),
        "pei_ug": _round(per_vessel["pei_ug"] * vessels),
        "pei_volume_ul": _round(per_vessel["pei_volume_ul"] * vessels),
        "complex_volume_ml": _round(per_vessel["complex_volume_ml"] * vessels),
        "diluent_volume_ul": _round(per_vessel["diluent_volume_ul"] * vessels),
    }


def compute_recipe(inputs: dict) -> dict:
    """根据归一化输入计算每孔与总量配方。

    公式（全部先按「未加余量」计算每孔用量）：
        DNA 体积 = DNA 质量 / DNA 母液浓度
        PEI 质量 = DNA 质量 × PEI:DNA 质量比
        PEI 体积 = PEI 质量 / PEI 母液浓度(按 mg/mL 与 µg/µL 数值相等)
        稀释液 = 复合物体积 - DNA 体积 - PEI 体积
    总量再按孔数和 (1 + 损耗余量/100) 放大。
    """
    vessels = int(inputs["vessels"])
    overage = float(inputs.get("overage_percent") or 0.0)
    factor = 1.0 + overage / 100.0

    dna_ug = float(inputs["dna_ug_per_vessel"])
    dna_volume = dna_ug / float(inputs["dna_stock_ug_per_ul"])
    pei_ug = dna_ug * float(inputs["pei_dna_mass_ratio"])
    # mg/mL 与 µg/µL 在数值上相等，因此可以直接相除得到 µL
    pei_volume = pei_ug / float(inputs["pei_stock_mg_per_ml"])
    complex_ml = float(inputs["complex_volume_ml"])
    diluent_ul = complex_ml * 1000.0 - dna_volume - pei_volume
    if diluent_ul < 0:
        raise TransfectionInputError(
            f"复合物体积太小：每孔 {complex_ml:g} mL（{complex_ml * 1000:g} µL）"
            f"不足以容纳 DNA {dna_volume:g} µL + PEI {pei_volume:g} µL"
        )

    per_vessel = {
        "dna_ug": _round(dna_ug),
        "dna_volume_ul": _round(dna_volume),
        "pei_ug": _round(pei_ug),
        "pei_volume_ul": _round(pei_volume),
        "complex_volume_ml": _round(complex_ml),
        "diluent_volume_ul": _round(diluent_ul),
    }
    cells = inputs.get("cells_per_vessel")
    if cells:
        per_vessel["cells_per_vessel"] = _round(cells)
        per_vessel["dna_ug_per_million_cells"] = _round(dna_ug / (cells / 1_000_000.0))

    requested = _totals(per_vessel, vessels)
    prepared = _totals(per_vessel, vessels * factor)
    prepared["overage_percent"] = _round(overage)

    warnings: list[str] = []
    if abs(diluent_ul) < 1e-9:
        warnings.append("复合物体积刚好等于 DNA 与 PEI 体积之和，没有稀释液余量，请确认 SOP")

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
            "diluent_volume_ul": "µL",
            "dna_ug_per_million_cells": "µg / 10⁶ cells",
        },
        "warnings": warnings,
    }


def calculate(payload: dict | None) -> dict:
    """归一化 → 计算 → 把输入回显合并进结果。"""
    inputs = normalize_inputs(payload)
    result = compute_recipe(inputs)
    result["inputs"] = dict(inputs)
    return result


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

"""细胞用途 → 目标接种密度：输入契约与算法接缝。

为什么单独一个模块
------------------
同一个细胞系在不同用途下目标密度不同（例如 HEK293「扩增」和「转染」），
而且目标密度应当由「对数生长期密度范围 + 下次取样期望密度 + 间隔」推导，
而不是继续往全局星期表里塞值。这里把「输入长什么样 / 单位是什么 /
结果怎么返回」固定下来，算法本身由项目所有者实现。

分工
----
* 本模块负责：输入归一化、单位统一、校验、结果结构整理。
* **算法由项目所有者实现**：``compute_target_density(inputs)``。
  当前函数体抛 ``NotImplementedError``，HTTP 接口会返回 501，
  客户端显示「算法待接入」。实现后接口与前端都不需要改。

单位约定
--------
* 所有密度都是 **×10⁶ cells/mL**，与现有的 C1 / C2 一致；
* 时间统一用 **小时**；接口也接受 ``interval_days``，会换算成小时；
* 体积用 mL。

接口约定
--------
``POST /api/density/plan`` 的请求体见 ``normalize_inputs`` 读取的字段；
响应见 ``merge_result``。算法未实现时返回 501 + ``algorithm_ready=false``。
逐字段的 Python/JSON 类型与前端展示映射见 ``docs/density-api.md``。
"""
from __future__ import annotations

import math

# 界面和接口共用这一份单位说明，避免两边各写各的
DENSITY_UNIT = "×10⁶ cells/mL"
TIME_UNIT = "小时"


class DensityInputError(ValueError):
    """输入不合法；接口层会把它转成 400。"""


def _number(value, label: str, *, optional: bool = False, positive: bool = True):
    """把输入转成 float；空字符串视为「没填」，而不是 0。"""
    if value is None or (isinstance(value, str) and not value.strip()):
        if optional:
            return None
        raise DensityInputError(f"缺少{label}")
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise DensityInputError(f"{label}必须是数字：{value!r}") from None
    if not math.isfinite(number):
        raise DensityInputError(f"{label}必须是有限数字：{value!r}")
    if positive and number <= 0:
        raise DensityInputError(f"{label}必须大于 0")
    return number


def normalize_inputs(payload: dict | None) -> dict:
    """校验并归一化请求体，返回算法可以直接使用的输入。

    字段（除特别标注外都是必填）：
        cell_line                细胞系代号，仅用于展示/记录，可为空
        use_case                 用途，如「扩增」「转染」，可为空
        log_phase_low            对数生长期密度下限（×10⁶/mL）
        log_phase_high           对数生长期密度上限（×10⁶/mL）
        expected_density         下次取样时期望达到的密度（×10⁶/mL）
        hours_until_sampling     距下次取样的时间（小时）
        或 interval_days         距下次取样的时间（天），二者只能给一个
        current_density          本次实测密度（×10⁶/mL，可选）
        target_volume_ml         目标体积（mL，可选）
        doubling_time_h          倍增时间（小时，可选）
    """
    if payload is None:
        payload = {}
    if not isinstance(payload, dict):
        raise DensityInputError("请求体必须是 JSON 对象")

    cell_line = str(payload.get("cell_line") or "").strip()
    use_case = str(payload.get("use_case") or payload.get("purpose") or "").strip()

    low = _number(payload.get("log_phase_low"), "对数期密度下限 log_phase_low")
    high = _number(payload.get("log_phase_high"), "对数期密度上限 log_phase_high")
    if high <= low:
        raise DensityInputError(
            f"对数期密度上限必须大于下限（当前下限 {low:g}、上限 {high:g}）"
        )

    expected = _number(
        payload.get("expected_density"), "下次取样期望密度 expected_density"
    )

    hours = _number(
        payload.get("hours_until_sampling"),
        "取样间隔 hours_until_sampling",
        optional=True,
    )
    days = _number(
        payload.get("interval_days"), "取样间隔 interval_days", optional=True
    )
    if hours is not None and days is not None:
        raise DensityInputError("hours_until_sampling 与 interval_days 只能给一个")
    if hours is None and days is None:
        raise DensityInputError("缺少取样间隔：hours_until_sampling 或 interval_days")
    hours = hours if hours is not None else days * 24

    current = _number(
        payload.get("current_density"), "本次实测密度 current_density", optional=True
    )
    volume = _number(
        payload.get("target_volume_ml"),
        "目标体积 target_volume_ml",
        optional=True,
    )
    doubling_time = _number(
        payload.get("doubling_time_h"),
        "倍增时间 doubling_time_h",
        optional=True,
    )

    # 这些不是「错误」，是算法和实验员都该看到的提醒；交给结果一起返回
    warnings: list[str] = []
    if expected > high:
        warnings.append(
            f"期望密度 {expected:g} 高于对数期上限 {high:g}，"
            "规划结果可能受密度抑制影响"
        )
    if current is not None and current < low:
        warnings.append(
            f"本次实测密度 {current:g} 低于对数期下限 {low:g}，"
            "细胞可能尚未进入对数期"
        )
    if current is not None and current > high:
        warnings.append(
            f"本次实测密度 {current:g} 高于对数期上限 {high:g}，"
            "建议先确认是否已经进入平台期"
        )

    return {
        "cell_line": cell_line,
        "use_case": use_case,
        "log_phase_low": low,
        "log_phase_high": high,
        "expected_density": expected,
        "hours_until_sampling": hours,
        "current_density": current,
        "target_volume_ml": volume,
        "doubling_time_h": doubling_time,
        "unit": DENSITY_UNIT,
        "warnings": warnings,
    }


def public_inputs(inputs: dict) -> dict:
    """给接口/客户端回显用的输入副本（去掉内部使用的 warnings）。"""
    return {key: value for key, value in inputs.items() if key != "warnings"}


def compute_target_density(inputs: dict) -> dict:
    """【由项目所有者实现】根据归一化输入计算本次建议的目标接种密度。

    参数
    ----
    inputs : dict
        已经过 :func:`normalize_inputs` 校验，字段与单位见该函数文档。
        所有密度均为 ×10⁶ cells/mL，时间均为小时。

    返回
    ----
    dict，至少包含 ``target_density``（×10⁶ cells/mL）。可选的键：

        target_density    建议的目标接种密度 C2
        doubling_time_h   实际采用的倍增时间（用于回显/记录）
        fold              从本次到下次取样的扩增倍数
        predicted_density 预计下次取样时的密度
        divisions         期间的分裂次数（log2(fold)）
        split_ratio       current_density / target_density
        v1                需要取用的原液体积（mL）
        medium            需要补加的培养基体积（mL）
        feasible          配方是否可行（V1 ≤ 目标体积）
        explain           界面上的一句话说明
        warnings          额外的中文提醒列表

    参考语义（不是实现，供对齐单位用）：
        若把「对数生长期密度范围」折算成有效倍增时间 Td，
        并已知距下次取样 Δt 与期望密度 Ch，则
            C2 ≈ Ch / 2 ** (Δt / Td)
        有本次实测密度 C1 时，split_ratio = C1 / C2，
        V1 = C2 × V2 / C1，medium = V2 − V1。

    当前状态
    --------
    尚未实现，故意抛 NotImplementedError；HTTP 层会把它转成 501，
    客户端据此显示「算法待接入」，不会污染数据库。
    """
    raise NotImplementedError(
        "目标密度算法尚未接入：请在 server/density.py 中实现 "
        "compute_target_density()。接口与前端已按约定就绪，无需改动。"
    )


def merge_result(inputs: dict, result: dict) -> dict:
    """把算法结果与输入回显、输入告警合并成统一响应结构。"""
    if not isinstance(result, dict):
        raise DensityInputError("compute_target_density 必须返回 dict")
    target = result.get("target_density")
    if target is None:
        raise DensityInputError("算法结果缺少 target_density")
    try:
        target_value = float(target)
    except (TypeError, ValueError):
        raise DensityInputError("算法返回的 target_density 必须是数字") from None
    if not math.isfinite(target_value) or target_value <= 0:
        raise DensityInputError("算法返回的 target_density 必须大于 0")

    merged = dict(result)
    merged["target_density"] = target_value
    algo_warnings = merged.pop("warnings", None) or []
    merged["inputs"] = public_inputs(inputs)
    merged["warnings"] = list(inputs.get("warnings") or []) + [
        str(item) for item in algo_warnings
    ]
    return merged


def plan(payload: dict | None) -> dict:
    """归一化 → 调用算法 → 合并结果。

    算法未实现时抛 NotImplementedError；接口层会单独处理成 501。
    """
    inputs = normalize_inputs(payload)
    # 传副本，避免算法顺手改掉输入回显
    result = compute_target_density(dict(inputs))
    return merge_result(inputs, result)


if __name__ == "__main__":  # 手动跑一下，确认校验与桩的行为
    demo = {
        "cell_line": "HEK293",
        "use_case": "转染",
        "log_phase_low": 0.3,
        "log_phase_high": 3.0,
        "expected_density": 2.5,
        "interval_days": 3,
    }
    print(public_inputs(normalize_inputs(demo)))
    try:
        plan(demo)
    except NotImplementedError as exc:
        print(f"算法桩：{exc}")

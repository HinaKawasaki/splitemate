"""转染前按目标密度分组计算稀释/浓缩操作，并维护复测状态。"""
from __future__ import annotations

DEFAULT_TOLERANCE = 0.1


def plan_tolerance(plan: dict) -> float:
    project = plan.get("project") or {}
    value = project.get("density_tolerance")
    try:
        tolerance = float(value)
    except (TypeError, ValueError):
        tolerance = DEFAULT_TOLERANCE
    return tolerance if tolerance > 0 else DEFAULT_TOLERANCE


def target_groups(plan: dict) -> list[dict]:
    groups: dict[float, dict] = {}
    for condition in plan.get("conditions") or []:
        target = float(condition["target_density"])
        calculation = condition.get("calculation") or {}
        working = float(calculation.get("working_volume_ml") or 0)
        item = groups.setdefault(
            target,
            {"target_density": target, "working_volume_ml": 0.0, "conditions": []},
        )
        item["working_volume_ml"] += working
        item["conditions"].append(condition)
    return [groups[key] for key in sorted(groups)]


def operation(
    target: float, current: float, working_volume_ml: float, tolerance: float
) -> dict:
    if abs(current - target) <= tolerance:
        return {
            "status": "READY",
            "action": "ready",
            "stock_volume_ml": None,
            "medium_volume_ml": None,
            "supernatant_removed_ml": None,
        }
    stock_volume = target * working_volume_ml / current
    if current > target:
        return {
            "status": "NEEDS_ACTION",
            "action": "dilute",
            "stock_volume_ml": stock_volume,
            "medium_volume_ml": working_volume_ml - stock_volume,
            "supernatant_removed_ml": 0.0,
        }
    return {
        "status": "NEEDS_ACTION",
        "action": "concentrate",
        "stock_volume_ml": stock_volume,
        "medium_volume_ml": working_volume_ml,
        "supernatant_removed_ml": stock_volume - working_volume_ml,
    }


def describe(group: dict) -> str:
    target = group["target_density"]
    current = group.get("current_density")
    tolerance = group.get("tolerance")
    action = group.get("action")
    working = group.get("working_volume_ml")
    if action == "ready":
        return (
            f"当前 {current:g} 与目标 {target:g} 相差在容差 ±{tolerance:g} 内，无需操作。"
        )
    if action == "awaiting_recount":
        return "已确认操作，等待复测结果。"
    if action == "count_missing" or current is None:
        return "尚未录入计数结果。"
    if action == "dilute":
        return (
            f"取原悬液 {group.get('stock_volume_ml'):g} mL，"
            f"加培养基 {group.get('medium_volume_ml'):g} mL，"
            f"配到目标 {target:g}（工作总体积 {working:g} mL）。"
        )
    if action == "concentrate":
        return (
            f"取原悬液 {group.get('stock_volume_ml'):g} mL，离心，"
            f"去上清 {group.get('supernatant_removed_ml'):g} mL，"
            f"用 {group.get('medium_volume_ml'):g} mL 培养基重悬，"
            f"配到目标 {target:g}（工作总体积 {working:g} mL）。"
        )
    return "-"


def sync_work(database, plan: dict) -> list[dict]:
    """把 plan 的实测密度同步为每个目标密度的初始工作状态。

    已有 AWAITING_RECOUNT 的工作行保持等待复测，不自动重算操作。
    没有实测密度时不创建工作行。
    """
    tolerance = plan_tolerance(plan)
    measured = plan.get("measured_density")
    groups = target_groups(plan)
    existing = database.list_density_work(int(plan["plan_id"]))
    by_target = {float(item["target_density"]): item for item in existing}
    rows = []
    for group in groups:
        target = float(group["target_density"])
        work = by_target.get(target)
        current = (
            float(work["current_density"])
            if work is not None
            else (float(measured) if measured is not None else None)
        )
        if current is None:
            rows.append(
                {
                    "target_density": target,
                    "working_volume_ml": group["working_volume_ml"],
                    "current_density": None,
                    "tolerance": tolerance,
                    "status": "WAIT_COUNT",
                    "action": "count_missing",
                    "stock_volume_ml": None,
                    "medium_volume_ml": None,
                    "supernatant_removed_ml": None,
                }
            )
            continue
        if work is not None and str(work.get("status")) == "AWAITING_RECOUNT":
            status = "AWAITING_RECOUNT"
            action = "awaiting_recount"
            stock_volume = work.get("stock_volume_ml")
            medium_volume = work.get("medium_volume_ml")
            supernatant = work.get("supernatant_removed_ml")
            # 工作行没有存上次操作体积，复测状态下不重复给出操作。
            stock_volume = medium_volume = supernatant = None
        else:
            result = operation(target, current, group["working_volume_ml"], tolerance)
            status = result["status"]
            action = result["action"]
            stock_volume = result["stock_volume_ml"]
            medium_volume = result["medium_volume_ml"]
            supernatant = result["supernatant_removed_ml"]
        database.upsert_density_work(
            int(plan["plan_id"]),
            target_density=target,
            current_density=current,
            tolerance=tolerance,
            status=status,
        )
        rows.append(
            {
                "target_density": target,
                "working_volume_ml": group["working_volume_ml"],
                "current_density": current,
                "tolerance": tolerance,
                "status": status,
                "action": action,
                "stock_volume_ml": stock_volume,
                "medium_volume_ml": medium_volume,
                "supernatant_removed_ml": supernatant,
            }
        )
    return rows

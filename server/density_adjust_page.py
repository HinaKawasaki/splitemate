"""转染前密度调整：按目标密度给出稀释/浓缩、确认日志和复测循环。"""
from __future__ import annotations

from html import escape as _e

import density_adjust
from transfection_plan_page import BASE_CSS


ACTION_LABELS = {
    "ready": "无需调整",
    "dilute": "稀释",
    "concentrate": "浓缩",
    "awaiting_recount": "等待复测",
    "count_missing": "等待计数",
    "recount": "复测",
}


def _n(value, digits: int = 4) -> str:
    if value is None or value == "":
        return "-"
    try:
        return f"{float(value):.{digits}g}"
    except (TypeError, ValueError):
        return str(value)


def _banner(message: str | None = None, error: str | None = None) -> str:
    if message:
        return f'<div class="banner ok">{_e(message)}</div>'
    if error:
        return f'<div class="banner err">{_e(error)}</div>'
    return ""


def operation_text(group: dict) -> str:
    target = group["target_density"]
    tolerance = group["tolerance"]
    action = group.get("action")
    working = group.get("working_volume_ml")
    if action == "ready":
        return (
            f"当前 {_n(group.get('current_density'))} 与目标 {_n(target)} "
            f"相差在容差 ±{_n(tolerance)} 内，无需操作。"
        )
    if action == "awaiting_recount":
        return "已确认操作，等待复测结果。"
    if action == "count_missing" or group.get("current_density") is None:
        return "尚未录入计数结果。"
    if action == "dilute":
        return (
            f"取原悬液 {_n(group.get('stock_volume_ml'))} mL，"
            f"加培养基 {_n(group.get('medium_volume_ml'))} mL，"
            f"配到目标 {_n(target)}（工作总体积 {_n(working)} mL）。"
        )
    if action == "concentrate":
        return (
            f"取原悬液 {_n(group.get('stock_volume_ml'))} mL，离心，"
            f"去上清 {_n(group.get('supernatant_removed_ml'))} mL，"
            f"用 {_n(group.get('medium_volume_ml'))} mL 培养基重悬，"
            f"配到目标 {_n(target)}（工作总体积 {_n(working)} mL）。"
        )
    return "-"


def render(
    plan: dict,
    groups: list[dict],
    logs: list[dict],
    *,
    message: str | None = None,
    error: str | None = None,
) -> str:
    plan_id = int(plan["plan_id"])
    for group in groups:
        group.setdefault("plan_id", plan_id)
    cards = []
    for group in groups:
        target = group["target_density"]
        current = group.get("current_density")
        status = group.get("status")
        action = group.get("action")
        body = operation_text(group)
        forms = ""
        if action in ("dilute", "concentrate"):
            forms = (
                "<form method='post' "
                f"action='/transfection/plans/{plan_id}/density/confirm'>"
                f"<input type='hidden' name='target_density' value='{target}'>"
                "操作人 <input name='operator'> "
                "备注 <input name='note'> "
                "<button type='submit'>确认已执行并记录日志</button></form>"
            )
        elif status == "AWAITING_RECOUNT":
            forms = (
                "<form method='post' "
                f"action='/transfection/plans/{plan_id}/density/recount'>"
                f"<input type='hidden' name='target_density' value='{target}'>"
                "复测密度（×10⁶ cells/mL）"
                " <input name='result_density' inputmode='decimal' required>"
                " 操作人 <input name='operator'>"
                " <button type='submit'>保存复测结果</button></form>"
            )
        cards.append(
            '<div class="card density-group">'
            f"<h3>目标密度 {_n(target)} ×10⁶ cells/mL</h3>"
            f"<p>当前密度 {_n(current)} ×10⁶ cells/mL · "
            f"容差 ±{_n(group.get('tolerance'))} · "
            f"状态 {_e(ACTION_LABELS.get(action, action))}</p>"
            f"<p>{_e(body)}</p>"
            f"{forms}</div>"
        )
    log_rows = "".join(
        "<tr>"
        f"<td>{_e(row.get('created_at'))}</td>"
        f"<td>{_n(row.get('target_density'))}</td>"
        f"<td>{_n(row.get('from_density'))}</td>"
        f"<td>{_e(ACTION_LABELS.get(str(row.get('action')), row.get('action')))}</td>"
        f"<td>{_n(row.get('stock_volume_ml'))}</td>"
        f"<td>{_n(row.get('medium_volume_ml'))}</td>"
        f"<td>{_n(row.get('supernatant_removed_ml'))}</td>"
        f"<td>{_n(row.get('result_density'))}</td>"
        f"<td>{_e(row.get('operator')) or '-'}</td>"
        "</tr>"
        for row in logs or []
    )
    log_html = (
        "<table><thead><tr><th>时间</th><th>目标</th><th>操作前密度</th>"
        "<th>动作</th><th>取液 mL</th><th>培养基 mL</th>"
        "<th>去上清 mL</th><th>复测密度</th><th>操作人</th></tr></thead>"
        f"<tbody>{log_rows}</tbody></table>"
        if log_rows
        else '<p class="hint">还没有密度调整日志。</p>'
    )
    return f"""<!doctype html>
<html lang="zh-CN">
<head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>转染前密度调整 #{plan_id} · SplitMate</title>
<style>{BASE_CSS}</style>
</head>
<body><main>
  <h1>转染前密度调整 · #{plan_id} {_e(plan.get("name"))}</h1>
  <p class="actions">
    <a class="btn secondary" href="/transfection/plans/{plan_id}">返回方案</a>
    <a class="btn secondary" href="/transfection/plans/{plan_id}/sheet">操作指导表</a>
  </p>
  {_banner(message, error)}
  <div class="card">
    <p class="small">实测来源密度：{_n(plan.get("measured_density"))} ×10⁶ cells/mL
      · 容差 ±{_n(density_adjust.plan_tolerance(plan))} ×10⁶ cells/mL</p>
    <p class="hint">不同目标密度分别准备一份工作悬液，各自记录稀释/浓缩操作、
      确认日志和复测。复测在容差内才结束；否则按新密度继续操作。</p>
  </div>
  {''.join(cards) if cards else '<div class="card"><p class="hint">请先在方案页录入计数结果。</p></div>'}
  <div class="card">
    <h2>密度调整日志（共 {len(logs or [])} 条）</h2>
    {log_html}
  </div>
</main></body></html>
"""

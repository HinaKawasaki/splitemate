"""转染过程追踪：D1 / D3-5 / 收获的密度、活率、直径与表达量/纯度。"""
from __future__ import annotations

from html import escape as _e

from transfection_plan_page import BASE_CSS, _vessel_unit


PROCESS_NUMERIC_FIELDS = (
    "d1_density",
    "d1_viability",
    "d1_diameter",
    "d35_density",
    "d35_viability",
    "d35_diameter",
    "harvest_density",
    "harvest_viability",
    "harvest_diameter",
    "titer_mg_per_l",
    "purity_percent",
    "feed_volume_ml",
)

PROCESS_TEXT_FIELDS = (
    "d1_at",
    "d35_at",
    "harvest_at",
    "note",
)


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


def _value(record: dict, field: str) -> str:
    value = record.get(field)
    if value is None:
        return ""
    return str(value)


def _feed_default(plan: dict, condition: dict) -> str:
    project = plan.get("project") or {}
    ratio = project.get("feed_ratio")
    if ratio is None:
        return ""
    calc = condition.get("calculation") or {}
    seeded = condition.get("seeded_volume_ml") or 0
    final_ml = float(calc.get("final_volume_ul_per_well") or 0) / 1000.0
    return f"{(float(seeded) + final_ml) * float(ratio):g}"


def parse_process_form(form, conditions: list[dict]) -> list[dict]:
    rows = []
    for condition in conditions:
        cid = str(condition.get("condition_id") or "")
        row = {
            "condition_id": cid,
            "batch_id": str(condition.get("batch_id") or ""),
        }
        for field in PROCESS_NUMERIC_FIELDS:
            raw = str(form.get(f"{field}__{cid}", "") or "").strip()
            if not raw:
                row[field] = None
                continue
            try:
                row[field] = float(raw)
            except ValueError:
                raise ValueError(
                    f"条件 {cid} 的 {field} 必须是数字：{raw!r}"
                ) from None
        for field in PROCESS_TEXT_FIELDS:
            row[field] = str(form.get(f"{field}__{cid}", "") or "").strip()
        rows.append(row)
    return rows


def render(
    plan: dict,
    process_rows: list[dict],
    *,
    message: str | None = None,
    error: str | None = None,
) -> str:
    plan_id = int(plan["plan_id"])
    conditions = plan.get("conditions") or []
    by_condition = {row.get("condition_id"): row for row in process_rows or []}
    project = plan.get("project") or {}
    group = plan.get("group") or {}
    unit = _vessel_unit(plan)
    rows_html = []
    for condition in conditions:
        cid = str(condition.get("condition_id") or "")
        record = by_condition.get(cid, {})
        batch_id = str(condition.get("batch_id") or record.get("batch_id") or "")
        label = condition.get("label") or cid
        field_prefix = cid
        def inp(field: str, default: str = "") -> str:
            value = _value(record, field)
            if value == "":
                value = default
            return (
                f'<input name="{field}__{_e(field_prefix)}" '
                f'value="{_e(value)}" inputmode="decimal">'
            )

        rows_html.append(
            "<tr>"
            f"<td><b>{_e(label)}</b><br><span class='small'>{_e(cid)}"
            + (f" · {_e(batch_id)}" if batch_id else "")
            + "</span></td>"
            f"<td>{inp('d1_density')}</td>"
            f"<td>{inp('d1_viability')}</td>"
            f"<td>{inp('d1_diameter')}</td>"
            f"<td>{inp('d35_density')}</td>"
            f"<td>{inp('d35_viability')}</td>"
            f"<td>{inp('d35_diameter')}</td>"
            f"<td>{inp('harvest_density')}</td>"
            f"<td>{inp('harvest_viability')}</td>"
            f"<td>{inp('harvest_diameter')}</td>"
            f"<td>{inp('titer_mg_per_l')}</td>"
            f"<td>{inp('purity_percent')}</td>"
            f"<td>{inp('feed_volume_ml', _feed_default(plan, condition))}</td>"
            f"<td>{inp('note')}</td>"
            "</tr>"
        )
    group_text = ""
    if group:
        group_text = (
            f"第{int(group.get('group_no') or 0)}组 · "
            f"代次 {_e(group.get('cell_passage')) or '-'} · "
            f"培养基 {_e(group.get('media_lot')) or '-'} · "
            f"摇床 {_e(group.get('shaker')) or '-'}"
        )
    return f"""<!doctype html>
<html lang="zh-CN">
<head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>转染过程追踪 #{plan_id} · SplitMate</title>
<style>
{BASE_CSS}
.process-wrap {{ overflow-x: auto; }}
.process-table {{ min-width: 1500px; }}
.process-table th {{ white-space: nowrap; }}
.process-table input {{ width: 5.5em; }}
.process-table td {{ padding: 5px 5px; }}
</style>
</head>
<body><main>
  <h1>转染过程追踪 · #{plan_id} {_e(plan.get("name"))}</h1>
  <p class="actions">
    <a class="btn secondary" href="/transfection/plans/{plan_id}">返回方案</a>
    <a class="btn secondary" target="_blank" rel="noopener"
       href="/transfection/plans/{plan_id}/sheet">操作指导表</a>
  </p>
  {_banner(message, error)}
  <div class="card">
    <p class="small">细胞系 {_e(plan.get("cell_line"))} · 日期 {_e(plan.get("planned_at"))}
      {(" · " + group_text) if group_text else ""} · 单位 {unit}</p>
    <p class="hint">记录 D1、D3-5 与收获时的密度/活率/直径，以及收获表达量和纯度；
      补料默认按项目补料比例计算，可手动修改。</p>
  </div>
  <form method="post" action="/transfection/plans/{plan_id}/process">
    <div class="card process-wrap">
      <table class="process-table">
        <thead>
          <tr><th rowspan="2">条件 / 批次</th>
            <th colspan="3">D1</th><th colspan="3">D3-5</th><th colspan="3">收获</th>
            <th rowspan="2">表达量<br>mg/L</th><th rowspan="2">纯度<br>%</th>
            <th rowspan="2">补料<br>mL</th><th rowspan="2">备注</th></tr>
          <tr><th>密度</th><th>活率</th><th>直径</th>
            <th>密度</th><th>活率</th><th>直径</th>
            <th>密度</th><th>活率</th><th>直径</th></tr>
        </thead>
        <tbody>{"".join(rows_html)}</tbody>
      </table>
    </div>
    <button type="submit">保存过程读数</button>
  </form>
</main></body></html>
"""

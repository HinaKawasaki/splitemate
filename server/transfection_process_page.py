"""转染过程追踪：D1 / D3-5 / 收获的密度、活率、直径与表达量/纯度。"""
from __future__ import annotations

import datetime as dt
import statistics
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

PROCESS_STAGES = ("D1", "D3-5", "HARVEST")
PROCESS_STAGE_LABELS = {"D1": "D1", "D3-5": "D3-5", "HARVEST": "收获"}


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
    measurement_count: int = 0,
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
    <a class="btn secondary" href="/transfection/plans/{plan_id}/measurements">
      多次计数明细{("（" + str(measurement_count) + " 条）") if measurement_count else ""}
    </a>
    <a class="btn secondary" target="_blank" rel="noopener"
       href="/transfection/plans/{plan_id}/sheet">操作指导表</a>
  </p>
  {_banner(message, error)}
  <div class="card">
    <p class="small">细胞系 {_e(plan.get("cell_line"))} · 日期 {_e(plan.get("planned_at"))}
      {(" · " + group_text) if group_text else ""} · 单位 {unit}</p>
    <p class="hint">记录 D1、D3-5 与收获时的密度/活率/直径，以及收获表达量和纯度；
      补料默认按项目补料比例计算，可手动修改。同一样品同一天多次取样计数，
      请在「多次计数明细」中逐次录入；本页保留每阶段一个汇总/单值。</p>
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


def parse_measurement_form(form, conditions: list[dict]) -> dict:
    """解析一次过程测量（条件、阶段、日期、密度/活率/直径）。"""
    cid = str(form.get("condition_id") or "").strip()
    condition = next(
        (
            item
            for item in conditions
            if str(item.get("condition_id") or "") == cid
        ),
        None,
    )
    if condition is None:
        raise ValueError("请选择有效的条件")
    stage = str(form.get("stage") or "").strip()
    if stage not in PROCESS_STAGES:
        raise ValueError("请选择有效阶段（D1 / D3-5 / 收获）")
    measured_at = str(form.get("measured_at") or "").strip()
    if measured_at:
        try:
            measured_at = dt.date.fromisoformat(measured_at).isoformat()
        except ValueError:
            raise ValueError("测量日期格式应为 YYYY-MM-DD") from None
    else:
        measured_at = dt.date.today().isoformat()
    sample_text = str(form.get("sample_no") or "").strip()
    sample_no = None
    if sample_text:
        try:
            sample_no = int(sample_text)
        except ValueError:
            raise ValueError("样本次序号必须是整数") from None
        if sample_no < 1:
            raise ValueError("样本次序号必须大于 0")
    values = {}
    for field, label in (
        ("density", "密度"),
        ("viability", "活率"),
        ("diameter", "直径"),
    ):
        raw = str(form.get(field) or "").strip()
        if not raw:
            values[field] = None
            continue
        try:
            values[field] = float(raw)
        except ValueError:
            raise ValueError(f"{label}必须是数字：{raw!r}") from None
    if all(value is None for value in values.values()):
        raise ValueError("密度、活率、直径至少填写一项")
    return {
        "condition_id": cid,
        "batch_id": str(condition.get("batch_id") or ""),
        "stage": stage,
        "measured_at": measured_at,
        "sample_no": sample_no,
        **values,
        "note": str(form.get("note") or "").strip(),
        "operator": str(form.get("operator") or "").strip(),
    }


def _mean_sd_cv(values: list[float]) -> tuple[float | None, float | None, float | None]:
    clean = [float(value) for value in values if value is not None]
    if not clean:
        return None, None, None
    mean = statistics.mean(clean)
    sd = statistics.stdev(clean) if len(clean) > 1 else None
    cv = (sd / mean * 100.0) if sd is not None and mean else None
    return mean, sd, cv


def _stat(value, digits: int = 4) -> str:
    if value is None:
        return "-"
    return f"{value:.{digits}g}"


def render_measurements(
    plan: dict,
    measurements: list[dict],
    *,
    message: str | None = None,
    error: str | None = None,
    form: dict | None = None,
) -> str:
    """过程多次测量：同条件/阶段/日期可多行，汇总显示均值和离散度。"""
    form = form or {}
    plan_id = int(plan["plan_id"])
    conditions = plan.get("conditions") or []
    condition_by_id = {
        str(item.get("condition_id") or ""): item for item in conditions
    }
    rows = measurements or []

    # 按条件/阶段汇总
    groups: dict[tuple[str, str], list[dict]] = {}
    for row in rows:
        key = (str(row.get("condition_id") or ""), str(row.get("stage") or ""))
        groups.setdefault(key, []).append(row)
    summary_rows = []
    for condition in conditions:
        cid = str(condition.get("condition_id") or "")
        for stage in PROCESS_STAGES:
            group_rows = groups.get((cid, stage)) or []
            if not group_rows:
                continue
            mean_density, sd_density, cv_density = _mean_sd_cv(
                [row.get("density") for row in group_rows]
            )
            mean_viability, _, _ = _mean_sd_cv(
                [row.get("viability") for row in group_rows]
            )
            mean_diameter, _, _ = _mean_sd_cv(
                [row.get("diameter") for row in group_rows]
            )
            label = condition.get("label") or cid
            batch = str(condition.get("batch_id") or "")
            summary_rows.append(
                "<tr>"
                f"<td><b>{_e(label)}</b><br><span class='small'>{_e(cid)}"
                + (f" · {_e(batch)}" if batch else "")
                + "</span></td>"
                f"<td>{_e(PROCESS_STAGE_LABELS[stage])}</td>"
                f"<td>{len(group_rows)}</td>"
                f"<td>{_stat(mean_density)}</td>"
                f"<td>{_stat(sd_density)}</td>"
                f"<td>{_stat(cv_density)}</td>"
                f"<td>{_stat(mean_viability)}</td>"
                f"<td>{_stat(mean_diameter)}</td>"
                "</tr>"
            )
    summary_html = (
        "<table><thead><tr><th>条件 / 批次</th><th>阶段</th><th>次数</th>"
        "<th>密度均值</th><th>密度 SD</th><th>密度 CV%</th>"
        "<th>活率均值</th><th>直径均值</th></tr></thead><tbody>"
        + "".join(summary_rows)
        + "</tbody></table>"
        if summary_rows
        else '<p class="hint">还没有多次测量记录。下面新增第一条。</p>'
    )

    detail_rows = []
    for row in rows:
        cid = str(row.get("condition_id") or "")
        label = (condition_by_id.get(cid) or {}).get("label") or cid
        detail_rows.append(
            "<tr>"
            f"<td><b>{_e(label)}</b><br><span class='small'>{_e(cid)}"
            + (f" · {_e(row.get('batch_id'))}" if row.get("batch_id") else "")
            + "</span></td>"
            f"<td>{_e(PROCESS_STAGE_LABELS.get(str(row.get('stage') or ''), row.get('stage')))}</td>"
            f"<td>{_e(row.get('measured_at')) or '-'}</td>"
            f"<td>{_e(str(row.get('sample_no'))) if row.get('sample_no') is not None else '-'}</td>"
            f"<td>{_stat(row.get('density'))}</td>"
            f"<td>{_stat(row.get('viability'))}</td>"
            f"<td>{_stat(row.get('diameter'))}</td>"
            f"<td>{_e(row.get('note'))}</td>"
            "<td><form method='post' style='display:inline'>"
            f"<input type='hidden' name='delete_measurement' value='{int(row['measurement_id'])}'>"
            "<button class='btn secondary' type='submit'>删除</button>"
            "</form></td>"
            "</tr>"
        )
    detail_html = (
        "<table><thead><tr><th>条件 / 批次</th><th>阶段</th><th>日期</th>"
        "<th>序号</th><th>密度</th><th>活率</th><th>直径</th><th>备注</th>"
        "<th>操作</th></tr></thead><tbody>"
        + "".join(detail_rows)
        + "</tbody></table>"
        if detail_rows
        else '<p class="hint">暂无明细。</p>'
    )

    condition_options = "".join(
        f'<option value="{_e(item.get("condition_id"))}"'
        f'{" selected" if str(form.get("condition_id") or "") == str(item.get("condition_id") or "") else ""}>'
        f'{_e(item.get("label") or item.get("condition_id"))}'
        f' · {_e(item.get("condition_id"))}'
        + (
            f' · {_e(item.get("batch_id"))}'
            if item.get("batch_id")
            else ""
        )
        + "</option>"
        for item in conditions
    )
    stage_options = "".join(
        f'<option value="{stage}"'
        f'{" selected" if str(form.get("stage") or "") == stage else ""}>'
        f"{_e(PROCESS_STAGE_LABELS[stage])}</option>"
        for stage in PROCESS_STAGES
    )
    date_value = str(form.get("measured_at") or dt.date.today().isoformat())

    return f"""<!doctype html>
<html lang="zh-CN">
<head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>过程多次测量 #{plan_id} · SplitMate</title>
<style>
{BASE_CSS}
table {{ width: 100%; }}
input, select {{ max-width: 100%; }}
</style>
</head>
<body><main>
  <h1>过程多次测量 · #{plan_id} {_e(plan.get("name"))}</h1>
  <p class="actions">
    <a class="btn secondary" href="/transfection/plans/{plan_id}/process">返回过程追踪</a>
    <a class="btn secondary" href="/transfection/plans/{plan_id}">返回方案</a>
  </p>
  {_banner(message, error)}
  <div class="card">
    <p class="small">细胞系 {_e(plan.get("cell_line"))} · 日期 {_e(plan.get("planned_at"))}
      · 单位 {_vessel_unit(plan)}</p>
    <p class="hint">同一个条件在同一阶段、同一天可以多次取样；每次单独一行。
      密度为每次计数的平均值（×10⁶ cells/mL）；活率（%）、直径（µm）按次填写。
      汇总表给出均值、SD 和 CV%，用来观察重复测量的离散度。</p>
  </div>

  <div class="card">
    <h2>按条件汇总</h2>
    {summary_html}
  </div>

  <div class="card">
    <h2>新增一次测量</h2>
    <form method="post" action="/transfection/plans/{plan_id}/measurements">
      <div class="grid">
        <label>条件
          <select name="condition_id" required>{condition_options}</select></label>
        <label>阶段
          <select name="stage" required>{stage_options}</select></label>
        <label>测量日期
          <input type="date" name="measured_at" value="{_e(date_value)}"></label>
        <label>样本次序号（可空，自动）
          <input name="sample_no" inputmode="numeric"
                 value="{_e(form.get('sample_no', ''))}" placeholder="如 1"></label>
        <label>密度（×10⁶ cells/mL）
          <input name="density" inputmode="decimal"
                 value="{_e(form.get('density', ''))}"></label>
        <label>活率（%）
          <input name="viability" inputmode="decimal"
                 value="{_e(form.get('viability', ''))}"></label>
        <label>直径（µm）
          <input name="diameter" inputmode="decimal"
                 value="{_e(form.get('diameter', ''))}"></label>
        <label>测量人
          <input name="operator" value="{_e(form.get('operator', ''))}"></label>
        <label>备注
          <input name="note" value="{_e(form.get('note', ''))}"></label>
      </div>
      <button type="submit">保存这次测量</button>
    </form>
  </div>

  <div class="card">
    <h2>测量明细（共 {len(rows)} 条）</h2>
    {detail_html}
  </div>
</main></body></html>
"""

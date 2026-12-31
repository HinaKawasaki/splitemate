"""转染实验方案的服务器端 HTML 页面。

包含：方案列表/导入、方案详情/计数更新、A4 操作指导表。
这些页面不依赖 Flet，浏览器直接打开即可；便于上传 CSV、打印与下载导出。
"""
from __future__ import annotations

import datetime as dt
from html import escape

import density_adjust
from page_links import api_base_url
from transfection_plan import ADJUSTMENT_LABELS, PLAN_SETTING_FIELDS

BASE_CSS = """
:root { color-scheme: light; }
* { box-sizing: border-box; }
body { font-family: system-ui, -apple-system, "Segoe UI", "Noto Sans CJK SC",
       "Microsoft YaHei", sans-serif; color: #111; background: #f5f6f8;
       margin: 0; padding: 18px; line-height: 1.5; }
main { max-width: 1180px; margin: 0 auto; }
h1 { font-size: 1.45rem; margin: 0 0 6px; }
h2 { font-size: 1.1rem; margin: 22px 0 8px; }
h3 { font-size: 1rem; margin: 0 0 6px; }
a { color: #1a5fb4; }
.card { background: #fff; border: 1px solid #dde1e7; border-radius: 10px;
        padding: 14px; margin: 12px 0; box-shadow: 0 1px 2px rgba(0,0,0,.04); }
.banner { padding: 10px 12px; border-radius: 8px; margin: 10px 0; }
.banner.ok { background: #e7f5ec; color: #166534; }
.banner.err { background: #fdeaea; color: #a50e0e; }
.banner.warn { background: #fff7e6; color: #8a5300; }
.hint { color: #5f6672; font-size: .84rem; margin: 4px 0; }
.grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr));
        gap: 10px; }
label { display: flex; flex-direction: column; gap: 4px; font-size: .82rem; }
input, select, textarea { padding: 8px; font-size: .95rem; border: 1px solid #bbb;
        border-radius: 6px; width: 100%; background: #fff; }
textarea { min-height: 150px; font-family: ui-monospace, SFMono-Regular, Menlo,
           Consolas, monospace; font-size: .82rem; }
button, .btn { display: inline-block; padding: 8px 14px; font-size: .9rem;
        border: 0; border-radius: 7px; background: #1a73e8; color: #fff;
        text-decoration: none; cursor: pointer; }
.btn.secondary { background: #eef1f6; color: #17365d; }
.btn.danger { background: #b3261e; color: #fff; }
button:active, .btn:active { opacity: .8; }
.actions { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
table { width: 100%; border-collapse: collapse; font-size: .84rem; }
th, td { border-bottom: 1px solid #e3e6eb; padding: 5px 7px;
         text-align: left; vertical-align: top; }
th { background: #f2f4f8; font-weight: 600; }
.warn-list { margin: 6px 0; padding-left: 18px; color: #9a5b00; font-size: .82rem; }
.error-text { color: #a50e0e; font-weight: 600; }
.totals { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
          gap: 8px; }
.totals div { background: #f2f5fa; border-radius: 8px; padding: 8px 10px;
              font-size: .82rem; }
.totals b { display: block; font-size: 1.05rem; }
.condition { border-top: 3px solid #d7e1ef; }
.small { font-size: .78rem; color: #5f6672; }
details > summary { cursor: pointer; font-weight: 600; margin: 6px 0; }
@media (max-width: 700px) {
  body { padding: 10px; }
  .card { padding: 10px; }
  table { font-size: .78rem; }
}
"""

SHEET_CSS = """
@page { size: A4; margin: 0; }
* { box-sizing: border-box; }
body { margin: 0; background: #eef0f3; color: #111;
       font-family: system-ui, -apple-system, "Segoe UI", "Noto Sans CJK SC",
       "Microsoft YaHei", sans-serif; }
.sheet-wrap { padding: 8px; display: flex; flex-direction: column; gap: 10px;
              align-items: center; }
.no-print { position: fixed; right: 16px; bottom: 16px; z-index: 20; }
.no-print a, .no-print button { display: inline-block; margin: 2px; padding: 8px 13px;
       border: 0; border-radius: 7px; background: #1a73e8; color: #fff;
       text-decoration: none; font-size: .9rem; cursor: pointer; }
.sheet-page { width: 210mm; height: 297mm; padding: 6mm; background: #fff;
              box-shadow: 0 2px 10px rgba(0,0,0,.12); display: flex;
              flex-direction: column; overflow: hidden; }
.sheet-header { display: flex; justify-content: space-between; align-items: baseline;
                border-bottom: 1px solid #999; padding-bottom: 1mm; margin-bottom: 1.5mm;
                font-size: 7.5pt; gap: 4mm; }
.sheet-header b { font-size: 10pt; }
.sheet-header .mark { color: #a15c00; }
.sheet-sop { font-size: 6.2pt; line-height: 1.25; border-bottom: 1px solid #ddd;
             padding-bottom: 1mm; margin-bottom: 1.5mm; }
.sheet-sop b { font-weight: 700; }
.boxes { flex: 1; display: grid; grid-template-columns: 1fr 1fr;
         grid-template-rows: repeat(3, 1fr); gap: 2mm; min-height: 0; }
.tx-box { border: 1px solid #333; padding: 1.5mm; overflow: hidden;
          font-size: 6.6pt; line-height: 1.3; display: flex; flex-direction: column; }
.tx-box.compact { font-size: 5.6pt; line-height: 1.22; }
.tx-box.compact .tx-plasmids { font-size: 5.2pt; }
.tx-title { font-size: 8.5pt; font-weight: 700; border-bottom: 1px solid #bbb;
            padding-bottom: .5mm; margin-bottom: .8mm; display: flex;
            justify-content: space-between; gap: 2mm; }
.tx-title .cell { font-size: 7pt; font-weight: 600; color: #333; }
.tx-line { margin: .5mm 0; }
.tx-line b { font-weight: 700; }
.tx-plasmids { width: 100%; border-collapse: collapse; margin: 1mm 0; font-size: 6.1pt; }
.tx-plasmids th, .tx-plasmids td { border-bottom: 1px solid #ddd; padding: .35mm .5mm;
                                   text-align: left; vertical-align: top; }
.tx-plasmids th { font-weight: 600; background: #f2f2f2; }
.tx-box .warn { color: #9a5b00; font-size: 5.8pt; margin-top: .5mm; }
.tx-box .error { color: #a50e0e; font-size: 6pt; }
.tx-box .fine { color: #555; font-size: 6pt; }
.tx-foot { margin-top: auto; border-top: 1px dashed #aaa; padding-top: .5mm;
           font-size: 6pt; color: #333; }
@media print {
  body { background: #fff; }
  .no-print { display: none; }
  .sheet-wrap { padding: 0; gap: 0; }
  .sheet-page { box-shadow: none; page-break-after: always; }
  .sheet-page:last-child { page-break-after: auto; }
}
"""


def _e(value) -> str:
    return escape("" if value is None else str(value))


def _n(value, digits: int = 4) -> str:
    if value is None or value == "":
        return "-"
    try:
        return f"{float(value):.{digits}g}"
    except (TypeError, ValueError):
        return _e(value)


def _cells(value) -> str:
    if value is None or value == "":
        return "-"
    try:
        return f"{float(value):,.0f}"
    except (TypeError, ValueError):
        return _e(value)


def _banner(message: str | None, error: str | None) -> str:
    if message:
        return f'<div class="banner ok">{_e(message)}</div>'
    if error:
        return f'<div class="banner err">{_e(error)}</div>'
    return ""


def _mode_options(current: str) -> str:
    labels = (
        ("final", "最终总体积（含 DNA/PEI）"),
        ("per_tube", "每管各加的稀释液"),
        ("per_tube_final", "每管最终体积（含母液）"),
    )
    return "".join(
        f'<option value="{key}"'
        f'{" selected" if str(current) == key else ""}>{_e(label)}</option>'
        for key, label in labels
    )


COMPLEX_MODE_LABELS = {
    "final": "最终总体积（含 DNA/PEI）",
    "per_tube": "每管各加的稀释液",
    "per_tube_final": "每管最终体积（含母液）",
}


def _vessel_unit(plan: dict) -> str:
    return "管" if str(plan.get("vessel_type") or "plate") == "tube" else "孔"


def _condition_title(label, condition_id) -> str:
    text = str(label or "").strip() or str(condition_id or "").strip()
    return text if text.startswith("条件") else f"条件 {text}"


def _plan_settings_inputs(defaults: dict) -> str:
    mode = str(defaults.get("complex_volume_mode") or "final")
    return f"""
<div class="grid">
  <label>PEI 母液浓度（mg/mL）
    <input name="pei_stock_mg_per_ml" inputmode="decimal"
           value="{_e(defaults.get('pei_stock_mg_per_ml', ''))}"></label>
  <label>PEI:DNA 质量比
    <input name="pei_dna_mass_ratio" inputmode="decimal"
           value="{_e(defaults.get('pei_dna_mass_ratio', ''))}"></label>
  <label>复合物体积口径
    <select name="complex_volume_mode">{_mode_options(mode)}</select></label>
  <label>DNA 管稀释液比例（%）
    <input name="dna_diluent_share_percent" inputmode="decimal"
           value="{_e(defaults.get('dna_diluent_share_percent', 50))}"></label>
  <label>损耗余量（%）
    <input name="overage_percent" inputmode="decimal"
           value="{_e(defaults.get('overage_percent', 0))}"></label>
  <label>移液下限（µL）
    <input name="min_pipette_volume_ul" inputmode="decimal"
           value="{_e(defaults.get('min_pipette_volume_ul', 1))}"></label>
</div>
"""


def render_list(
    plans: list[dict],
    defaults: dict,
    *,
    message: str | None = None,
    error: str | None = None,
    form: dict | None = None,
    home_url: str = "/",
) -> str:
    today = dt.date.today().isoformat()
    form = form or {}
    settings_for_form = dict(defaults)
    for key in PLAN_SETTING_FIELDS:
        if key in form and str(form.get(key) or "").strip():
            settings_for_form[key] = form.get(key)
    planned_at_value = str(form.get("planned_at") or today)
    if plans:
        rows = []
        for plan in plans:
            plan_id = int(plan["plan_id"])
            measured = plan.get("measured_density")
            density_text = (
                f'{_n(measured)} ×10⁶/mL' if measured is not None else "待计数"
            )
            status = "已记录" if plan.get("run_id") else "待执行"
            rows.append(
                "<tr>"
                f"<td>#{plan_id}</td>"
                f"<td>{_e(plan.get('name'))}</td>"
                f"<td>{_e(plan.get('planned_at'))}</td>"
                f"<td>{_e(plan.get('cell_line'))}</td>"
                f"<td>{int(plan.get('condition_count') or 0)}</td>"
                f"<td>{int(plan.get('plasmid_count') or 0)}</td>"
                f"<td>{density_text}</td>"
                f"<td>{status}</td>"
                '<td class="actions">'
                f'<a class="btn secondary" href="/transfection/plans/{plan_id}">查看/编辑</a>'
                f'<a class="btn secondary" target="_blank" rel="noopener" '
                f'href="/transfection/plans/{plan_id}/sheet">操作指导表</a>'
                "</td></tr>"
            )
        plan_table = (
            "<table><thead><tr><th>编号</th><th>方案</th><th>实验日期</th>"
            "<th>细胞系</th><th>条件</th><th>质粒行</th><th>计数</th>"
            "<th>状态</th><th>操作</th></tr></thead><tbody>"
            + "".join(rows)
            + "</tbody></table>"
        )
    else:
        plan_table = '<p class="hint">还没有转染实验方案。</p>'

    return f"""<!doctype html>
<html lang="zh-CN">
<head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>转染实验方案 · SplitMate</title>
<style>{BASE_CSS}</style>
</head>
<body><main>
  <h1>转染实验方案</h1>
  <p class="hint">
    批量导入条件 → 转染前计数并比较实测/目标密度 → 逐条件决定稀释或浓缩 →
    按每 10⁶ 细胞计算实际 DNA → 打开独立操作指导表或导出 CSV/XLSX。
  </p>
  <p class="actions">
    <a class="btn secondary" href="{_e(home_url)}">返回首页</a>
    <a class="btn" href="/projects/new">新建项目</a>
    <a class="btn secondary" href="/projects">项目列表</a>
    <a class="btn secondary" href="/settings">工艺设置</a>
    <a class="btn secondary" href="{api_base_url()}/api/transfection/plans/import-template.csv"
       download>下载长表 CSV 模板</a>
  </p>
  {_banner(message, error)}

  <div class="card">
    <h2>新建方案（批量导入）</h2>
    <form method="post" action="/transfection/plans/import"
          enctype="multipart/form-data">
      <div class="grid">
        <label>方案名称（可留空）
          <input name="name" value="{_e(form.get('name', ''))}"
                 placeholder="如 HEK293 PEI 条件筛选"></label>
        <label>实验日期
          <input type="date" name="planned_at" value="{_e(planned_at_value)}"></label>
        <label>细胞系（必填）
          <input name="cell_line" required value="{_e(form.get('cell_line', ''))}"
                 placeholder="如 HEK293"></label>
        <label>操作人
          <input name="operator" value="{_e(form.get('operator', ''))}"></label>
        <label>实测细胞密度（×10⁶ cells/mL，可计数后填）
          <input name="measured_density" inputmode="decimal"
                 value="{_e(form.get('measured_density', ''))}" placeholder="如 2.0"></label>
        <label>计数时间（可选）
          <input name="measured_at" value="{_e(form.get('measured_at', ''))}"
                 placeholder="2026-12-30T10:00:00"></label>
        <label>可用细胞悬液体积（mL，可选）
          <input name="stock_volume_ml" inputmode="decimal"
                 value="{_e(form.get('stock_volume_ml', ''))}"></label>
      </div>
      <div class="grid">
        <label>方案备注
          <input name="note" value="{_e(form.get('note', ''))}"></label>
      </div>
      <h3 style="margin-top:14px">方案级默认参数（CSV 中可逐条件覆盖）</h3>
      {_plan_settings_inputs(settings_for_form)}
      <div class="grid" style="margin-top:10px">
        <label>上传长表 CSV 文件
          <input type="file" name="file" accept=".csv,text/csv"></label>
        <label>或粘贴长表 CSV 文本
          <textarea name="csv_text" placeholder="condition_id, ...">{_e(form.get('csv_text', ''))}</textarea></label>
      </div>
      <p class="hint">
        长表：一行一个「条件-质粒」组合；同一 condition_id 的多行表示共转染。
        必需列：<code>{_e("condition_id, target_density_x1e6_per_ml, seeded_volume_ml, medium_volume_ml, wells, complex_volume_ml, plasmid_name, dna_ug_per_million_cells, dna_stock_ug_per_ul")}</code>。
        同时提供文件和文本时以文件为准。
      </p>
      <button type="submit">导入 CSV 并创建方案</button>
    </form>
  </div>

  <div class="card">
    <h2>已有方案</h2>
    {plan_table}
  </div>
</main></body></html>
"""


def _condition_card(condition: dict, plan: dict) -> str:
    calc = condition.get("calculation") or {}
    label = condition.get("label") or condition.get("condition_id")
    title = _condition_title(label, condition.get("condition_id"))
    unit = _vessel_unit(plan)
    batch_id = str(condition.get("batch_id") or "").strip()
    batch_html = f" · {_e(batch_id)}" if batch_id else ""
    adjustment = ADJUSTMENT_LABELS.get(
        str(calc.get("adjustment") or ""), str(calc.get("adjustment") or "")
    )
    warning_items = "".join(
        f"<li>{_e(item)}</li>" for item in (calc.get("warnings") or [])
    )
    warning_html = (
        f'<ul class="warn-list">{warning_items}</ul>' if warning_items else ""
    )
    error_html = (
        f'<p class="error-text">配方错误：{_e(calc.get("error"))}</p>'
        if calc.get("error")
        else ""
    )
    plasmid_rows = []
    for plasmid in calc.get("plasmids") or []:
        plasmid_rows.append(
            "<tr>"
            f'<td>{_e(plasmid.get("name"))}</td>'
            f'<td>{_e(plasmid.get("target_gene"))}</td>'
            f'<td>{_n(plasmid.get("dna_ug_per_million_cells"))}</td>'
            f'<td>{_n(plasmid.get("dna_ug_per_well"))} µg</td>'
            f'<td>{_n(plasmid.get("dna_stock_ug_per_ul"))} µg/µL</td>'
            f'<td>{_n(plasmid.get("dna_stock_volume_ul_per_well"))} µL</td>'
            f'<td>{_n(plasmid.get("dna_ug_prepared"))} µg</td>'
            f'<td>{_n(plasmid.get("dna_stock_volume_ul_prepared"))} µL</td>'
            "</tr>"
        )
    if not plasmid_rows:
        plasmid_rows.append('<tr><td colspan="8">（无）</td></tr>')
    return f"""
<div class="card condition">
  <h3>{_e(title)} <span class="small">· {_e(condition.get("condition_id"))}
  · {_e(condition.get("cell_line"))}{batch_html}</span></h3>
  <div class="totals">
    <div>密度调整<b>{_e(adjustment)}</b></div>
    <div>工作密度<b>{_n(calc.get("working_density"))} ×10⁶/mL</b></div>
    <div>每{unit}细胞数<b>{_cells(calc.get("cells_per_well"))}</b></div>
    <div>细胞悬液取用量<b>{_n(calc.get("cell_stock_volume_ml"))} mL</b></div>
    <div>补液/重悬<b>{_n(calc.get("medium_to_add_ml"))} mL</b></div>
    <div>去上清<b>{_n(calc.get("supernatant_removed_ml"))} mL</b></div>
    <div>宿主培养基合计<b>{_n(calc.get("host_medium_total_ml"))} mL</b></div>
    <div>最终体积/{unit}<b>{_n(calc.get("final_volume_ul_per_well"))} µL</b></div>
  </div>
  <p class="small">
    目标密度 {_n(condition.get("target_density"))} ×10⁶/mL ·
    每{unit}细胞悬液 {_n(condition.get("seeded_volume_ml"))} mL ·
    {int(condition.get("wells") or 0)} {unit} ·
    每{unit}培养基 {_n(condition.get("medium_volume_ml"))} mL ·
    复合物体积 {_n(condition.get("complex_volume_ml"))} mL
    （{_e(COMPLEX_MODE_LABELS.get(str(condition.get("complex_volume_mode")), condition.get("complex_volume_mode")))}）
  </p>
  <table>
    <thead><tr><th>质粒</th><th>目的基因</th><th>µg/10⁶ cells</th>
      <th>实际 µg/{unit}</th><th>母液</th><th>母液 µL/{unit}</th>
      <th>实际 µg（含余量）</th><th>母液 µL（含余量）</th></tr></thead>
    <tbody>{' '.join(plasmid_rows)}</tbody>
  </table>
  <p class="small">
    总 DNA {_n(calc.get("dna_ug_per_well_total"))} µg/{unit}，
    建议配制 {_n(calc.get("dna_ug_prepared_total"))} µg；
    DNA 管稀释液 {_n(calc.get("dna_tube_diluent_ul_prepared"))} µL，
    质粒稀释倍数 {_n(calc.get("dna_dilution_factor"))}（稀释液/母液 {_n(calc.get("dna_diluent_to_stock_ratio"))}）；
    PEI {_n(calc.get("pei_ug_per_well"))} µg/{unit}、
    {_n(calc.get("pei_volume_ul_per_well"))} µL/{unit}，
    建议配制 PEI {_n(calc.get("pei_ug_prepared"))} µg、
    PEI 管稀释液 {_n(calc.get("pei_tube_diluent_ul_prepared"))} µL。
  </p>
  {error_html}{warning_html}
</div>
"""


def render_detail(
    plan: dict,
    *,
    message: str | None = None,
    error: str | None = None,
    batches: list[dict] | None = None,
    density_groups: list[dict] | None = None,
) -> str:
    plan_id = int(plan["plan_id"])
    settings = plan.get("settings") or {}
    totals = plan.get("totals") or {}
    status = "已保存为转染记录" if plan.get("run_id") else "待执行"
    measured = plan.get("measured_density")
    unit = _vessel_unit(plan)
    project = plan.get("project") or {}
    group = plan.get("group") or {}
    group_batch_ids = group.get("batch_ids") or []
    project_link = (
        f'<a class="btn secondary" href="/projects/{int(plan["project_id"])}">项目</a>'
        if plan.get("project_id")
        else ""
    )
    batch_range = ""
    if group_batch_ids:
        batch_range = (
            f"{group_batch_ids[0]}"
            + (f" – {group_batch_ids[-1]}" if len(group_batch_ids) > 1 else "")
        )
    group_card = ""
    if project or group:
        group_card = f"""
  <div class="card">
    <h2>项目与实验组</h2>
    <div class="grid">
      <div><span class="small">项目</span><br>{_e(project.get("name")) or "-"}</div>
      <div><span class="small">细胞系</span><br>{_e(project.get("cell_line")) or "-"}</div>
      <div><span class="small">实验组</span><br>{_e(group.get("group_no")) or "-"}</div>
      <div><span class="small">计划日期</span><br>{_e(group.get("planned_date")) or "-"}</div>
      <div><span class="small">细胞代次</span><br>{_e(group.get("cell_passage")) or "-"}</div>
      <div><span class="small">培养基批号</span><br>{_e(group.get("media_lot")) or "-"}</div>
      <div><span class="small">摇床</span><br>{_e(group.get("shaker")) or "-"}</div>
      <div><span class="small">批次号</span><br>{_e(batch_range) or "-"}</div>
    </div>
  </div>
"""
    batches = batches or []
    recorded = bool(plan.get("run_id"))
    can_commit = (
        measured is not None
        and int(totals.get("error_count") or 0) == 0
        and float(totals.get("stock_volume_shortfall_ml") or 0) <= 0
    )
    plan_warnings = plan.get("warnings") or []
    warning_html = (
        '<div class="banner warn"><ul class="warn-list">'
        + "".join(f"<li>{_e(item)}</li>" for item in plan_warnings)
        + "</ul></div>"
        if plan_warnings
        else ""
    )
    density_groups = density_groups or []
    alert_groups = [
        group
        for group in density_groups
        if group.get("status") in ("NEEDS_ACTION", "AWAITING_RECOUNT")
    ]
    density_dialog = ""
    if alert_groups:
        cards = []
        for group in alert_groups:
            target = group["target_density"]
            action = group.get("action")
            if action in ("dilute", "concentrate"):
                control = (
                    "<form method='post' "
                    f"action='/transfection/plans/{plan_id}/density/confirm'>"
                    f"<input type='hidden' name='target_density' value='{target}'>"
                    "<button type='submit'>确认已执行并记录日志</button></form>"
                )
            else:
                control = (
                    f'<a class="btn" href="/transfection/plans/{plan_id}/density">'
                    "填写复测结果</a>"
                )
            cards.append(
                "<div class='density-alert-item'>"
                f"<b>目标密度 {_n(target)} ×10⁶ cells/mL</b>"
                f"<p>{_e(density_adjust.describe(group))}</p>"
                f"{control}</div>"
            )
        density_dialog = f"""
  <dialog open id="density-dialog">
    <h2>密度调整提示</h2>
    <p>以下目标密度需要操作或等待复测；确认后会记录日志并进入复测。</p>
    {''.join(cards)}
    <p class="actions">
      <a class="btn secondary" href="/transfection/plans/{plan_id}/density">
        进入完整密度调整页面</a>
      <button type="button" onclick="document.getElementById('density-dialog').close()">
        稍后处理</button>
    </p>
  </dialog>
"""
    conditions_html = "".join(
        _condition_card(condition, plan) for condition in plan.get("conditions") or []
    )
    updates_html = ""
    reimport_html = ""
    if not recorded:
        updates_html = f"""
  {updates_html}
"""
        reimport_html = f"""
  <div class="card">
    <details>
      <summary>重新导入条件 CSV（替换现有条件）</summary>
      <form method="post" action="/transfection/plans/{plan_id}/import"
            enctype="multipart/form-data">
        <div class="grid">
          <label>上传修正后的长表 CSV
            <input type="file" name="file" accept=".csv,text/csv"></label>
          <label>或粘贴长表 CSV
            <textarea name="csv_text"></textarea></label>
        </div>
        <button type="submit">替换条件并重算</button>
      </form>
    </details>
  </div>
"""

    run_id = plan.get("run_id")
    if recorded:
        commit_html = (
            f'<div class="banner ok">已保存为转染记录 #{_e(run_id)}。'
            f' <a href="/transfection/runs/{_e(run_id)}/card" target="_blank" '
            'rel="noopener">查看转染操作卡</a></div>'
        )
    elif measured is None:
        commit_html = (
            '<div class="card"><h2>保存为转染记录</h2>'
            '<p class="hint">请先录入计数结果并重算，方案需要基于实测细胞密度才能保存。</p></div>'
        )
    elif int(totals.get("error_count") or 0) > 0:
        commit_html = (
            '<div class="card"><h2>保存为转染记录</h2>'
            '<p class="hint">方案中仍有配方错误，请先修正后再保存。</p></div>'
        )
    elif float(totals.get("stock_volume_shortfall_ml") or 0) > 0:
        commit_html = (
            '<div class="card"><h2>保存为转染记录</h2>'
            '<p class="hint">细胞悬液需求超过可用量，请先补足或调整条件。</p></div>'
        )
    elif not batches:
        commit_html = (
            '<div class="card"><h2>保存为转染记录</h2>'
            '<p class="hint">还没有可用的细胞批次，请先在传代页面记录一个来源批次。</p></div>'
        )
    else:
        batch_options = ['<option value="">请选择来源细胞批次</option>']
        for batch in batches:
            batch_id = batch.get("batch_id")
            if not batch_id:
                continue
            batch_options.append(
                f'<option value="{_e(batch_id)}">{_e(batch_id)} · '
                f'{_e(batch.get("cell_line"))} · P{_e(batch.get("passage"))} · '
                f'{_e(batch.get("status"))}</option>'
            )
        commit_html = f"""
  <div class="card">
    <h2>保存为转染记录</h2>
    <form method="post" action="/transfection/plans/{plan_id}/run">
      <div class="grid">
        <label>来源细胞批次
          <select name="batch_id" required>{''.join(batch_options)}</select></label>
        <label>执行日期
          <input type="date" name="date" value="{_e(plan.get('planned_at'))}"></label>
        <label>操作人
          <input name="operator" value="{_e(plan.get('operator') or '')}"></label>
        <label>DNA 批号（可选）
          <input name="dna_lot" value=""></label>
        <label>PEI 批号（可选）
          <input name="pei_lot" value=""></label>
        <label>备注
          <input name="note" value="{_e(plan.get('note') or '')}"></label>
        <label>转染后建立新批次
          <select name="create_output">
            <option value="1" selected>是（写入谱系）</option>
            <option value="0">否</option>
          </select></label>
      </div>
      <p class="hint">保存会创建 TRANSFECT 动作和一条转染记录；方案保留并变为已记录，
        之后不能再修改方案。</p>
      <button type="submit">保存为转染记录</button>
    </form>
  </div>
"""
    return f"""<!doctype html>
<html lang="zh-CN">
<head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>方案 #{plan_id} · {_e(plan.get("name"))}</title>
<style>{BASE_CSS}
dialog#density-dialog {{ max-width: 680px; border: 1px solid #333;
  border-radius: 10px; padding: 18px; }}
.density-alert-item {{ border-top: 1px solid #ddd; padding: 8px 0; }}
</style>
</head>
<body><main>
  {density_dialog}
  <h1>方案 #{plan_id} · {_e(plan.get("name"))}</h1>
  <p class="actions">
    <a class="btn secondary" href="/transfection/plans">返回方案列表</a>
    {project_link}
    <a class="btn" target="_blank" rel="noopener"
       href="/transfection/plans/{plan_id}/sheet">打开操作指导表（新页面）</a>
    <a class="btn secondary" href="/transfection/plans/{plan_id}/process">转染过程追踪</a>
    <a class="btn secondary" href="/transfection/plans/{plan_id}/density">密度调整</a>
    <a class="btn secondary" href="{api_base_url()}/api/transfection/plans/{plan_id}/export.csv">导出 CSV</a>
    <a class="btn secondary" href="{api_base_url()}/api/transfection/plans/{plan_id}/export.xlsx">导出 XLSX</a>
    <a class="btn secondary" href="{api_base_url()}/api/transfection/plans/import-template.csv"
       download>下载导入模板</a>
  </p>
  {_banner(message, error)}
  {warning_html}
  {group_card}

  <div class="card">
    <h2>基本信息</h2>
    <div class="grid">
      <div><span class="small">实验日期</span><br>{_e(plan.get("planned_at"))}</div>
      <div><span class="small">细胞系</span><br>{_e(plan.get("cell_line"))}</div>
      <div><span class="small">操作人</span><br>{_e(plan.get("operator")) or "-"}</div>
      <div><span class="small">状态</span><br>{status}</div>
      <div><span class="small">实测密度</span><br>{_n(measured)} ×10⁶/mL</div>
      <div><span class="small">计数时间</span><br>{_e(plan.get("measured_at")) or "-"}</div>
      <div><span class="small">可用悬液</span><br>{_n(plan.get("stock_volume_ml"))} mL</div>
      <div><span class="small">转染记录</span><br>{_e(plan.get("run_id")) or "-"}</div>
      <div><span class="small">容器</span><br>{_e(project.get("vessel_label") or ("生物反应管" if str(plan.get("vessel_type")) == "tube" else "孔板"))}</div>
      <div><span class="small">每{unit}细胞悬液</span><br>{_n(plan.get("seeded_volume_ml"))} mL</div>
    </div>
    <p class="hint">方案级默认参数：PEI 母液 {_e(settings.get("pei_stock_mg_per_ml"))} mg/mL；
      PEI:DNA {_e(settings.get("pei_dna_mass_ratio"))}；
      口径 {_e(COMPLEX_MODE_LABELS.get(str(settings.get("complex_volume_mode")), settings.get("complex_volume_mode")))}；
      DNA 管比例 {_e(settings.get("dna_diluent_share_percent"))}%；
      余量 {_e(settings.get("overage_percent"))}%；
      移液下限 {_e(settings.get("min_pipette_volume_ul"))} µL。</p>
    <p class="small">备注：{_e(plan.get("note")) or "-"}</p>
  </div>

  <div class="card">
    <h2>录入/更新计数结果</h2>
    <form method="post" action="/transfection/plans/{plan_id}/update">
      <div class="grid">
        <label>实测细胞密度（×10⁶ cells/mL）
          <input name="measured_density" inputmode="decimal"
                 value="{_e(measured if measured is not None else '')}"></label>
        <label>计数时间（ISO，可选）
          <input name="measured_at" value="{_e(plan.get('measured_at') or '')}"></label>
        <label>可用细胞悬液体积（mL，可选）
          <input name="stock_volume_ml" inputmode="decimal"
                 value="{_e(plan.get('stock_volume_ml') if plan.get('stock_volume_ml') is not None else '')}"></label>
        <label>备注
          <input name="note" value="{_e(plan.get('note') or '')}"></label>
      </div>
      <p class="hint">保存后会立即按实测密度重算全部条件的稀释/浓缩与实际 DNA。</p>
      <button type="submit">更新计数并重算</button>
    </form>
  </div>

  <div class="card">
    <h2>总量</h2>
    <div class="totals">
      <div>条件数<b>{int(totals.get("condition_count") or 0)}</b></div>
      <div>总{unit}数<b>{int(totals.get("wells") or 0)}</b></div>
      <div>建议准备细胞<b>{_cells(totals.get("cells_prepared"))}</b></div>
      <div>细胞悬液需求<b>{_n(totals.get("cell_stock_volume_ml"))} mL</b></div>
      <div>可用悬液<b>{_n(totals.get("stock_volume_available_ml"))} mL</b></div>
      <div>缺口<b>{_n(totals.get("stock_volume_shortfall_ml"))} mL</b></div>
      <div>宿主培养基合计<b>{_n(totals.get("host_medium_ml"))} mL</b></div>
      <div>总 DNA（建议配制）<b>{_n(totals.get("dna_ug_prepared"))} µg</b></div>
    </div>
  </div>

  {commit_html}

  <h2>各条件明细</h2>
  {conditions_html}

  {reimport_html}
</main></body></html>
"""


def _cell_adjustment_text(calc: dict) -> str:
    adjustment = calc.get("adjustment")
    measured = calc.get("measured_density")
    stock_ml = calc.get("cell_stock_volume_ml")
    medium_ml = calc.get("medium_to_add_ml")
    supernatant_ml = calc.get("supernatant_removed_ml")
    target = calc.get("target_density")
    if adjustment == "dilute":
        return (
            f"取 {_n(stock_ml)} mL 细胞悬液（实测 {_n(measured)}×10⁶/mL），"
            f"补培养基至 {_n(calc.get('working_volume_ml'))} mL"
            f"（{_n(target)}×10⁶/mL）"
        )
    if adjustment == "concentrate":
        return (
            f"取 {_n(stock_ml)} mL 细胞悬液（实测 {_n(measured)}×10⁶/mL），"
            f"离心弃上清至 {_n(calc.get('working_volume_ml'))} mL，"
            f"用 {_n(medium_ml)} mL 培养基重悬（{_n(target)}×10⁶/mL）"
        )
    if adjustment == "none":
        return f"无需调整，取 {_n(stock_ml)} mL 细胞悬液（{_n(target)}×10⁶/mL）"
    if adjustment == "no_adjust":
        return (
            f"不调整，取 {_n(stock_ml)} mL 细胞悬液"
            f"（{_n(measured)}×10⁶/mL）"
        )
    return (
        f"待计数，按目标 {_n(target)}×10⁶/mL 暂算，取 {_n(stock_ml)} mL 悬液"
    )


def _sheet_box(condition: dict, plan: dict) -> str:
    calc = condition.get("calculation") or {}
    label = condition.get("label") or condition.get("condition_id")
    title = _condition_title(label, condition.get("condition_id"))
    unit = _vessel_unit(plan)
    cell_line = condition.get("cell_line") or plan.get("cell_line") or ""
    batch_id = str(condition.get("batch_id") or "").strip()
    batch_html = f" · {_e(batch_id)}" if batch_id else ""
    error = calc.get("error")
    if error:
        return (
            '<div class="tx-box">'
            f'<div class="tx-title"><span>{_e(title)}</span>'
            f'<span class="cell">{_e(cell_line)}</span></div>'
            f'<div class="error">配方错误：{_e(error)}</div>'
            "</div>"
        )
    plasmid_rows = "".join(
        "<tr>"
        f"<td>{_e(item.get('name'))}"
        + (f"<br><span class='fine'>{_e(item.get('target_gene'))}</span>" if item.get("target_gene") else "")
        + f"</td><td>{_n(item.get('dna_ug_per_well'))} µg</td>"
        f"<td>{_n(item.get('dna_stock_volume_ul_per_well'))} µL</td>"
        f"<td>{_n(item.get('dna_stock_volume_ul_prepared'))} µL</td>"
        "</tr>"
        for item in calc.get("plasmids") or []
    )
    if not plasmid_rows:
        plasmid_rows = '<tr><td colspan="4">（无）</td></tr>'
    warnings = calc.get("warnings") or []
    warning_html = ""
    if warnings:
        shown = warnings[:4]
        more = len(warnings) - len(shown)
        warning_html = '<div class="warn">⚠ ' + "；".join(
            _e(item) for item in shown
        ) + (f"；等 {more} 条" if more > 0 else "") + "</div>"
    adjustment_label = ADJUSTMENT_LABELS.get(
        str(calc.get("adjustment") or ""), str(calc.get("adjustment") or "")
    )
    provisional_mark = (
        " · 待计数（按目标暂算）"
        if calc.get("provisional") and calc.get("adjustment") != "count_missing"
        else ""
    )
    box_class = (
        "tx-box compact"
        if len(calc.get("plasmids") or []) > 2 or len(warnings) > 2
        else "tx-box"
    )
    return f"""
<div class="{box_class}">
  <div class="tx-title"><span>{_e(title)}{batch_html}</span>
    <span class="cell">{_e(cell_line)}</span></div>
  <div class="tx-line"><b>{_e(adjustment_label)}</b>{provisional_mark} ·
    {int(condition.get("wells") or 0)} {unit} · 目标 {_n(calc.get("target_density"))}×10⁶/mL
  </div>
  <div class="tx-line">{_e(_cell_adjustment_text(calc))}</div>
  <div class="tx-line">每{unit} {_cells(calc.get("cells_per_well"))} cells，
    细胞悬液 {_n(condition.get("seeded_volume_ml"))} mL/{unit}；
    宿主培养基 {_n(condition.get("medium_volume_ml"))} mL/{unit}
    （含余量 {_n(calc.get("medium_prepared_total_ml"))} mL/条件，
    合计 {_n(calc.get("host_medium_total_ml"))} mL）
  </div>
  <table class="tx-plasmids">
    <thead><tr><th>质粒 / 目的基因</th><th>实际/{unit}</th>
      <th>母液/{unit}</th><th>母液配制</th></tr></thead>
    <tbody>{plasmid_rows}</tbody>
  </table>
  <div class="tx-line"><b>DNA 管</b>：母液 {_n(calc.get("dna_stock_volume_ul_prepared_total"))} µL
    + 稀释液 {_n(calc.get("dna_tube_diluent_ul_prepared"))} µL
    → {_n(calc.get("dna_tube_volume_ul_prepared"))} µL（含余量）；
    质粒稀释倍数 {_n(calc.get("dna_dilution_factor"))}
  </div>
  <div class="tx-line"><b>PEI</b>：{_n(condition.get("pei_dna_mass_ratio"))}:1 ·
    {_n(calc.get("pei_ug_per_well"))} µg/{unit} /
    {_n(calc.get("pei_volume_ul_per_well"))} µL/{unit}；
    PEI 管 {_n(calc.get("pei_volume_ul_prepared"))} µL + 稀释液
    {_n(calc.get("pei_tube_diluent_ul_prepared"))} µL（含余量）
  </div>
  <div class="tx-line"><b>建议配制</b>：DNA {_n(calc.get("dna_ug_prepared_total"))} µg ·
    PEI {_n(calc.get("pei_ug_prepared"))} µg ·
    最终 {_n(calc.get("final_volume_ul_prepared"))} µL/条件
  </div>
  {warning_html}
</div>
"""


def render_sheet(plan: dict) -> str:
    conditions = plan.get("conditions") or []
    total_pages = max(1, (len(conditions) + 5) // 6)
    project = plan.get("project") or {}
    group = plan.get("group") or {}
    group_bits = []
    if group:
        group_bits.append(f"第{int(group.get('group_no') or 0)}组")
        for field, label in (
            ("cell_passage", "代次"),
            ("media_lot", "培养基"),
            ("shaker", "摇床"),
        ):
            if group.get(field):
                group_bits.append(f"{label} {group[field]}")
    group_text = " · ".join(group_bits)
    sop_text = str(plan.get("note") or project.get("fixed_sop") or "").strip()
    feed_text = ""
    if project and conditions:
        feed_ratio = project.get("feed_ratio")
        if feed_ratio is not None:
            first_calc = conditions[0].get("calculation") or {}
            seeded = plan.get("seeded_volume_ml")
            if seeded is None:
                seeded = conditions[0].get("seeded_volume_ml") or 0
            final_ml = float(first_calc.get("final_volume_ul_per_well") or 0) / 1000.0
            feed_ml = (float(seeded) + final_ml) * float(feed_ratio)
            feed_text = (
                f"24 h 补料 {feed_ml:g} mL/管（总体积的 {float(feed_ratio) * 100:g}%）；"
                f"{float(project.get('harvest_days') or 7):g} D 收获"
            )
    sop_html = ""
    if group_text or sop_text or feed_text:
        parts = []
        if group_text:
            parts.append(f"<b>本组</b>：{_e(group_text)}")
        if sop_text:
            parts.append(f"<b>固定 SOP</b>：{_e(sop_text)}")
        if feed_text:
            parts.append(_e(feed_text))
        sop_html = '<div class="sheet-sop">' + "　".join(parts) + "</div>"
    page_parts = []
    for page_index in range(total_pages):
        chunk = conditions[page_index * 6 : page_index * 6 + 6]
        boxes = "".join(_sheet_box(condition, plan) for condition in chunk)
        marks = []
        if plan.get("provisional"):
            marks.append("未计数（按目标暂算）")
        if (plan.get("totals") or {}).get("stock_volume_shortfall_ml", 0) > 0:
            marks.append("细胞悬液不足")
        mark_text = (
            f'<span class="mark">⚠ {_e("；".join(marks))}</span>' if marks else ""
        )
        page_parts.append(
            '<div class="sheet-page">'
            '<div class="sheet-header"><div>'
            f'<b>转染操作指导表</b> · {_e(plan.get("name"))}</div>'
            f'<div>{_e(plan.get("planned_at"))} · {_e(plan.get("cell_line"))} · '
            f'第 {page_index + 1}/{total_pages} 页 {mark_text}</div></div>'
            f"{sop_html}"
            f'<div class="boxes">{boxes}</div>'
            "</div>"
        )
    return f"""<!doctype html>
<html lang="zh-CN">
<head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>操作指导表 · {_e(plan.get("name"))}</title>
<style>{SHEET_CSS}</style>
</head>
<body>
<div class="no-print">
  <a href="/transfection/plans/{int(plan["plan_id"])}">返回方案</a>
  <button onclick="window.print()">打印</button>
</div>
<div class="sheet-wrap">
{''.join(page_parts)}
</div>
</body></html>
"""

"""转染操作卡：把一次转染记录的配方快照渲染成可打印 HTML。

只读快照，不访问数据库、不重新计算。配色与排版尽量简单，手机/实验室电脑
用浏览器打开即可打印；不依赖外网字体或脚本。
"""
from __future__ import annotations

from html import escape

from transfection_plan import ADJUSTMENT_LABELS


def _num(value, digits: int = 4) -> str:
    if value is None or value == "":
        return "-"
    try:
        return f"{float(value):.{digits}g}"
    except (TypeError, ValueError):
        return escape(str(value))


def _minute(value) -> str:
    return escape(str(value if value not in (None, "") else "-"))


def _recipe_table(per: dict, prepared: dict) -> str:
    rows = [
        (
            "DNA",
            f'{_num(per.get("dna_ug"))} µg（{_num(per.get("dna_volume_ul"))} µL）',
            f'{_num(prepared.get("dna_ug"))} µg'
            f'（{_num(prepared.get("dna_volume_ul"))} µL）',
        ),
        (
            "PEI",
            f'{_num(per.get("pei_ug"))} µg（{_num(per.get("pei_volume_ul"))} µL）',
            f'{_num(prepared.get("pei_ug"))} µg'
            f'（{_num(prepared.get("pei_volume_ul"))} µL）',
        ),
        (
            "DNA 管稀释液",
            f'{_num(per.get("tube_a_diluent_ul"))} µL',
            f'{_num(prepared.get("tube_a_diluent_ul"))} µL',
        ),
        (
            "PEI 管稀释液",
            f'{_num(per.get("tube_b_diluent_ul"))} µL',
            f'{_num(prepared.get("tube_b_diluent_ul"))} µL',
        ),
        (
            "DNA 管总体积",
            f'{_num(per.get("tube_a_volume_ul"))} µL',
            f'{_num(prepared.get("tube_a_volume_ul"))} µL',
        ),
        (
            "PEI 管总体积",
            f'{_num(per.get("tube_b_volume_ul"))} µL',
            f'{_num(prepared.get("tube_b_volume_ul"))} µL',
        ),
        (
            "最终体积",
            f'{_num(per.get("final_volume_ul"))} µL',
            f'{_num(prepared.get("final_volume_ul"))} µL',
        ),
    ]
    body = "".join(
        f"<tr><th>{escape(name)}</th><td>{per_value}</td>"
        f"<td>{prep_value}</td></tr>"
        for name, per_value, prep_value in rows
    )
    return (
        '<table class="recipe"><thead><tr><th>项目</th><th>每孔</th>'
        f"<th>建议配制</th></tr></thead><tbody>{body}</tbody></table>"
    )


def _advice_html(advice: list[dict]) -> str:
    if not advice:
        return ""
    items = []
    for item in advice:
        label = escape(str(item.get("label") or item.get("reagent") or ""))
        factor = _num(item.get("dilution_factor"))
        working = _num(item.get("working_concentration"))
        unit = escape(str(item.get("stock_unit") or ""))
        needed = _num(item.get("working_volume_needed_ul"))
        prepare = _num(item.get("prepare_volume_ul"))
        stock_take = _num(item.get("stock_volume_ul"))
        diluent = _num(item.get("diluent_volume_ul"))
        after = item.get("tube_diluent_after_ul")
        extra = _num(item.get("extra_volume_ul"))
        if after is not None:
            adjust = (
                f"换用工作液时该管稀释液减少 {extra} µL，改为 "
                f"{_num(after)} µL；最终体积不变。"
            )
        else:
            adjust = (
                f"工作液比母液多带 {extra} µL，超过当前该管可用稀释液；"
                "请增大复合物体积或提高该管分液比例。"
            )
        items.append(
            f"<li><b>{label}</b>：按 1:{factor} 稀释成 {working} {unit} 工作液，"
            f"需 {needed} µL；建议配制 {prepare} µL"
            f"（取 {stock_take} µL 母液 + {diluent} µL 稀释液）。{adjust}</li>"
        )
    return "<h3>预稀释建议</h3><ul class=\"advice\">" + "".join(items) + "</ul>"


def _group_html(group: dict) -> str:
    inputs = group.get("inputs") or {}
    recipe = group.get("recipe") or {}
    per = recipe.get("per_vessel") or {}
    prepared = recipe.get("prepared") or {}
    label = str(group.get("label") or "").strip() or "全部"
    overage = float(prepared.get("overage_percent") or 0)
    mode = str(inputs.get("complex_volume_mode") or "final")
    mode_label = "每管各加的稀释液" if mode == "per_tube" else "最终总体积（含母液）"
    meta = (
        f'孔/皿：{_num(inputs.get("vessels"))}　'
        f'每孔 DNA：{_num(inputs.get("dna_ug_per_vessel"))} µg　'
        f'PEI:DNA：{_num(inputs.get("pei_dna_mass_ratio"))}　'
        f'复合物体积：{_num(inputs.get("complex_volume_ml"))} mL（{mode_label}）　'
        f'余量：{_num(inputs.get("overage_percent"))}%'
    )
    if inputs.get("cells_per_vessel"):
        meta += f'　每孔细胞：{_num(inputs.get("cells_per_vessel"))}'
    warnings = recipe.get("warnings") or []
    warning_html = ""
    if warnings:
        warning_html = "<ul class=\"warn\">" + "".join(
            f"<li>{escape(str(warning))}</li>" for warning in warnings
        ) + "</ul>"
    plan_html = ""
    plan_calc = recipe.get("plan_calculation")
    if isinstance(plan_calc, dict):
        plasmids = plan_calc.get("plasmids") or []
        plasmid_rows = "".join(
            "<tr>"
            f"<td>{escape(str(item.get('name') or ''))}</td>"
            f"<td>{escape(str(item.get('target_gene') or ''))}</td>"
            f"<td>{_num(item.get('dna_ug_per_well'))} µg</td>"
            f"<td>{_num(item.get('dna_stock_volume_ul_per_well'))} µL</td>"
            f"<td>{_num(item.get('dna_ug_prepared'))} µg</td>"
            f"<td>{_num(item.get('dna_stock_volume_ul_prepared'))} µL</td>"
            "</tr>"
            for item in plasmids
        )
        plasmid_table = (
            '<table class="recipe"><thead><tr><th>质粒</th><th>目的基因</th>'
            "<th>实际/孔</th><th>母液/孔</th><th>实际（含余量）</th>"
            f"<th>母液（含余量）</th></tr></thead><tbody>{plasmid_rows}</tbody></table>"
        )
        adjustment = ADJUSTMENT_LABELS.get(
            str(plan_calc.get("adjustment") or ""),
            str(plan_calc.get("adjustment") or ""),
        )
        plan_html = (
            f'<p class="meta">细胞调整：{escape(adjustment)}；'
            f'取悬液 {_num(plan_calc.get("cell_stock_volume_ml"))} mL；'
            f'补液/重悬 {_num(plan_calc.get("medium_to_add_ml"))} mL；'
            f'每孔 {_num(plan_calc.get("cells_per_well"))} cells；'
            f'宿主培养基合计 {_num(plan_calc.get("host_medium_total_ml"))} mL。</p>'
            f"{plasmid_table}"
        )
    return (
        '<section class="group">'
        f"<h2>组 {escape(label)}</h2>"
        f'<p class="meta">{meta}</p>'
        f"{_recipe_table(per, prepared)}"
        f'<p class="hint">右列 = 按孔数与 {_num(overage)}% 余量放大后的配制总量。</p>'
        f"{plan_html}"
        f"{_advice_html(recipe.get('dilution_advice') or [])}"
        f"{warning_html}"
        "</section>"
    )


def render(run: dict) -> str:
    """把 get_transfection_run 的返回渲染成完整 HTML 操作卡。"""
    groups = run.get("groups") or []
    run_id = run.get("run_id")
    date = run.get("performed_at") or run.get("config", {}).get("date") or "-"
    header_rows = [
        ("转染记录", f"#{run_id}"),
        ("日期", date),
        ("板型/容器", run.get("vessel_label") or "-"),
        ("来源批次", run.get("batch_id") or "-"),
        ("输出批次", run.get("output_batch_id") or "（未建立）"),
        ("操作人", run.get("operator") or "-"),
        ("DNA 批号", run.get("dna_lot") or "-"),
        ("PEI 批号", run.get("pei_lot") or "-"),
    ]
    if run.get("note"):
        header_rows.append(("备注", run.get("note")))
    header = "".join(
        f"<tr><th>{escape(name)}</th><td>{_minute(value)}</td></tr>"
        for name, value in header_rows
    )
    groups_html = "".join(_group_html(group) for group in groups)
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>转染操作卡 #{escape(str(run_id))}</title>
<style>
  :root {{ color-scheme: light; }}
  body {{ font-family: system-ui, -apple-system, "Segoe UI", "Noto Sans CJK SC",
         "Microsoft YaHei", sans-serif; color: #111; max-width: 900px;
         margin: 0 auto; padding: 18px; line-height: 1.5; }}
  h1 {{ font-size: 1.45rem; margin: 0 0 10px; }}
  h2 {{ font-size: 1.1rem; margin: 20px 0 6px; padding-bottom: 3px;
        border-bottom: 1px solid #ddd; }}
  h3 {{ font-size: .95rem; margin: 12px 0 4px; }}
  table {{ width: 100%; border-collapse: collapse; font-size: .9rem; }}
  th, td {{ text-align: left; padding: 5px 7px; border-bottom: 1px solid #e2e2e2;
            vertical-align: top; }}
  th {{ width: 28%; font-weight: 600; background: #f7f7f9; }}
  .meta {{ font-size: .85rem; color: #333; background: #f7f7f9; padding: 7px 9px;
           border-radius: 6px; }}
  .hint {{ font-size: .78rem; color: #666; margin: 4px 0 0; }}
  .warn {{ color: #a15c00; }}
  .advice {{ font-size: .88rem; }}
  .group {{ break-inside: avoid; page-break-inside: avoid; margin-bottom: 18px; }}
  .print-btn {{ position: fixed; right: 16px; bottom: 16px; padding: 10px 16px;
                border: 0; border-radius: 8px; background: #1a73e8; color: #fff;
                font-size: .95rem; }}
  @media print {{
    body {{ max-width: none; padding: 0; }}
    .print-btn {{ display: none; }}
    .group {{ break-inside: avoid; }}
  }}
</style>
</head>
<body>
  <h1>转染操作卡</h1>
  <table>{header}</table>
  {groups_html}
  <p class="hint">由 SplitMate 生成；配方为保存时的快照，未包含效率/存活率读数。</p>
  <button class="print-btn" onclick="window.print()">打印</button>
</body>
</html>
"""

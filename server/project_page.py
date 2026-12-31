"""项目页面：项目列表、新建项目、项目详情与 1–3 个实验组。"""
from __future__ import annotations

import datetime as dt
import re
from html import escape as _e

from transfection_plan_page import BASE_CSS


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


def _group_field(form: dict, group_no: int, name: str, default: str = "") -> str:
    return str(form.get(f"group_{group_no}_{name}") or default)


def _form_plasmids(form: dict) -> list[dict]:
    indices = sorted(
        {
            int(match.group(1))
            for key in form.keys()
            for match in [re.match(r"plasmid_name_(\d+)$", str(key))]
            if match
        }
    )
    if indices:
        return [
            {
                "name": form.get(f"plasmid_name_{index}") or "",
                "target": form.get(f"plasmid_target_{index}") or "",
                "dna_stock_ug_per_ul": form.get(f"plasmid_stock_{index}") or "1.0",
                "mass_ratio": form.get(f"plasmid_ratio_{index}") or "1",
            }
            for index in indices[:20]
        ]
    plasmids = form.get("plasmids")
    if isinstance(plasmids, list) and plasmids:
        return [dict(item) for item in plasmids]
    legacy = []
    for prefix in ("a", "b"):
        name = str(form.get(f"plasmid_{prefix}_name") or "").strip()
        if not name:
            continue
        legacy.append(
            {
                "name": name,
                "target": form.get(f"plasmid_{prefix}_target") or "",
                "dna_stock_ug_per_ul": form.get(
                    f"dna_stock_{prefix}_ug_per_ul"
                )
                or "1.0",
                "mass_ratio": form.get(f"dna_mass_ratio_{prefix}") or "1",
            }
        )
    return legacy


def _plasmid_row(index: int, item: dict) -> str:
    return (
        '<div class="plasmid-row">'
        "<label>质粒名称 <input name=\"plasmid_name_"
        + str(index)
        + '" value="'
        + _e(str(item.get("name") or ""))
        + '" required></label>'
        "<label>目的基因 <input name=\"plasmid_target_"
        + str(index)
        + '" value="'
        + _e(str(item.get("target") or ""))
        + '"></label>'
        "<label>母液 µg/µL <input name=\"plasmid_stock_"
        + str(index)
        + '" inputmode="decimal" value="'
        + _e(str(item.get("dna_stock_ug_per_ul") or "1.0"))
        + '"></label>'
        "<label>质量比 <input name=\"plasmid_ratio_"
        + str(index)
        + '" inputmode="decimal" value="'
        + _e(str(item.get("mass_ratio") or "1"))
        + '"></label>'
        '<button type="button" class="btn secondary" '
        'onclick="removePlasmidRow(this)">移除</button>'
        "</div>"
    )


def _plasmid_rows(form: dict) -> str:
    rows = _form_plasmids(form) or [{"name": "", "mass_ratio": "1"}]
    return "".join(_plasmid_row(index, item) for index, item in enumerate(rows))


def _plasmid_count(form: dict) -> int:
    return max(1, len(_form_plasmids(form)))


def _plasmid_table(project: dict) -> str:
    plasmids = list(project.get("plasmids") or [])
    if not plasmids:
        for prefix in ("a", "b"):
            name = str(project.get(f"plasmid_{prefix}_name") or "").strip()
            if not name:
                continue
            plasmids.append(
                {
                    "name": name,
                    "target": project.get(f"plasmid_{prefix}_target") or "",
                    "dna_stock_ug_per_ul": project.get(
                        f"dna_stock_{prefix}_ug_per_ul"
                    )
                    or 1.0,
                    "mass_ratio": project.get(f"dna_mass_ratio_{prefix}") or 1.0,
                }
            )
    if not plasmids:
        return '<p class="hint">未填写质粒组分。</p>'
    rows = "".join(
        "<tr>"
        f"<td>{_e(item.get('name'))}</td>"
        f"<td>{_e(item.get('target')) or '-'}</td>"
        f"<td>{_n(item.get('dna_stock_ug_per_ul'))} µg/µL</td>"
        f"<td>{_n(item.get('mass_ratio'))}</td>"
        "</tr>"
        for item in plasmids
    )
    return (
        "<h3>质粒组分（1..N）</h3>"
        "<table><thead><tr><th>质粒</th><th>目的基因</th>"
        "<th>母液</th><th>质量比</th></tr></thead>"
        f"<tbody>{rows}</tbody></table>"
    )


def _group_rows(form: dict) -> str:
    rows = []
    for group_no in (1, 2, 3):
        prefix = _group_field(form, group_no, "prefix")
        count = _group_field(form, group_no, "count")
        status = _group_field(
            form, group_no, "status", "ACTIVE" if group_no == 1 else "PLANNED"
        )
        rows.append(
            f"""
  <div class="card">
    <h3>第 {group_no} 组</h3>
    <div class="grid">
      <label>计划日期
        <input type="date" name="group_{group_no}_date"
               value="{_e(_group_field(form, group_no, 'date'))}"></label>
      <label>批次前缀
        <input name="group_{group_no}_prefix" value="{_e(prefix)}"
               placeholder="如 TF-20260101"></label>
      <label>批次号数量
        <input name="group_{group_no}_count" inputmode="numeric"
               value="{_e(count)}" placeholder="18"></label>
      <label>状态
        <select name="group_{group_no}_status">
          <option value="ACTIVE"{" selected" if status == "ACTIVE" else ""}>ACTIVE</option>
          <option value="PLANNED"{" selected" if status == "PLANNED" else ""}>PLANNED</option>
          <option value="COMPLETED"{" selected" if status == "COMPLETED" else ""}>COMPLETED</option>
        </select></label>
      <label>细胞代次（可选）
        <input name="group_{group_no}_passage"
               value="{_e(_group_field(form, group_no, 'passage'))}"
               placeholder="如 P12"></label>
      <label>培养基批号（可选）
        <input name="group_{group_no}_media_lot"
               value="{_e(_group_field(form, group_no, 'media_lot'))}"
               placeholder="如 M20261230"></label>
      <label>摇床（可选）
        <input name="group_{group_no}_shaker"
               value="{_e(_group_field(form, group_no, 'shaker'))}"
               placeholder="如 S1"></label>
    </div>
    <p class="hint">批次号按「前缀-序号」生成，如 {_e(prefix or "前缀")}-1 … {_e(prefix or "前缀")}-{_e(count or "N")}；
      留空前缀和数量可暂不创建该组。</p>
  </div>
"""
        )
    return "".join(rows)


def render_new(
    form: dict,
    *,
    error: str | None = None,
    home_url: str = "/",
    form_action: str = "/projects/new",
    page_title: str = "新建项目",
    submit_label: str = "创建项目并生成第 1 组方案",
    intro: str | None = None,
    back_url: str = "/projects",
    back_label: str = "项目列表",
) -> str:
    intro_text = intro or (
        "一个项目可以包含 1–3 个不同日期的实验组；每组有独立的批次号、细胞代次、"
        "培养基批号和摇床。首组方案会在创建项目时按宽表设计自动生成。"
    )
    plasmid_count = _plasmid_count(form)
    return f"""<!doctype html>
<html lang="zh-CN">
<head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{_e(page_title)} · SplitMate</title>
<style>{BASE_CSS}
.plasmid-row {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
  gap: 8px; align-items: end; border: 1px solid #ddd; border-radius: 8px;
  padding: 8px; margin: 8px 0; }}
</style>
</head>
<body><main>
  <h1>{_e(page_title)}</h1>
  <p class="hint">
    {_e(intro_text)}
  </p>
  <p class="actions">
    <a class="btn secondary" href="{_e(home_url)}">返回首页</a>
    <a class="btn secondary" href="{_e(back_url)}">{_e(back_label)}</a>
    <a class="btn secondary" href="/transfection/plans">转染方案</a>
  </p>
  {_banner(error=error)}
  <form method="post" action="{_e(form_action)}" enctype="multipart/form-data">
    <div class="card">
      <h2>项目基本信息</h2>
      <div class="grid">
        <label>项目名称（必填）
          <input name="name" required value="{_e(form.get('name', ''))}"
                 placeholder="如 HEK293 瞬转小试"></label>
        <label>细胞系（必填）
          <input name="cell_line" required value="{_e(form.get('cell_line', ''))}"
                 placeholder="如 HEK293"></label>
        <label>操作人
          <input name="operator" value="{_e(form.get('operator', ''))}"></label>
        <label>容器类型
          <select name="vessel_type">
            <option value="tube"{" selected" if form.get('vessel_type') == 'tube' else ""}>生物反应管</option>
            <option value="plate"{" selected" if form.get('vessel_type') == 'plate' else ""}>孔板</option>
          </select></label>
        <label>容器名称
          <input name="vessel_label" value="{_e(form.get('vessel_label', '生物反应管'))}"></label>
        <label>项目备注
          <input name="note" value="{_e(form.get('note', ''))}"></label>
      </div>
    </div>

    <div class="card">
      <h2>每管/每孔体系</h2>
      <div class="grid">
        <label>细胞悬液体积（mL/管）
          <input name="seeded_volume_ml" inputmode="decimal"
                 value="{_e(form.get('seeded_volume_ml', '10'))}"></label>
        <label>额外宿主培养基（mL/管）
          <input name="medium_volume_ml" inputmode="decimal"
                 value="{_e(form.get('medium_volume_ml', '0'))}"></label>
        <label>每条件管数
          <input name="vessels_per_condition" inputmode="numeric"
                 value="{_e(form.get('vessels_per_condition', '1'))}"></label>
        <label>复合物体积（mL）
          <input name="complex_volume_ml" inputmode="decimal"
                 value="{_e(form.get('complex_volume_ml', '0.5'))}"></label>
        <label>复合物体积口径
          <select name="complex_volume_mode">
            <option value="per_tube_final"{" selected" if form.get('complex_volume_mode') == 'per_tube_final' else ""}>每管最终体积（含母液）</option>
            <option value="final"{" selected" if form.get('complex_volume_mode') == 'final' else ""}>最终总体积</option>
            <option value="per_tube"{" selected" if form.get('complex_volume_mode') == 'per_tube' else ""}>每管各加的稀释液</option>
          </select></label>
        <label>补料比例（总体积）
          <input name="feed_ratio" inputmode="decimal"
                 value="{_e(form.get('feed_ratio', '0.1'))}"></label>
        <label>收获天数
          <input name="harvest_days" inputmode="decimal"
                 value="{_e(form.get('harvest_days', '7'))}"></label>
        <label>密度容差（×10⁶ cells/mL）
          <input name="density_tolerance" inputmode="decimal"
                 value="{_e(form.get('density_tolerance', '0.1'))}"></label>
      </div>
      <p class="hint">密度容差按项目设置：|当前密度 − 目标密度| ≤ 容差时
        不需要再调整。工艺改进可设 0.1；探索性质粒可放宽。</p>
    </div>

    <div class="card">
      <h2>质粒组分（1..N）</h2>
      <div id="plasmid-rows">{_plasmid_rows(form)}</div>
      <p><button type="button" onclick="addPlasmidRow()">添加质粒</button></p>
      <div class="grid">
        <label>PEI 母液（mg/mL）
          <input name="pei_stock_mg_per_ml" inputmode="decimal"
                 value="{_e(form.get('pei_stock_mg_per_ml', '1.0'))}"></label>
      </div>
      <p class="hint">支持 1 个、2 个或更多质粒；设计表的 DNA 用量按总 DNA 计，
        各质粒按质量比自动拆分。质量比不需要手动凑成整数，系统会按总和归一。</p>
    </div>

    <div class="card">
      <h2>固定 SOP</h2>
      <label>固定 SOP（会写入方案备注并打印在操作表）
        <textarea name="fixed_sop" rows="3">{_e(form.get('fixed_sop', ''))}</textarea></label>
    </div>

    <div class="card">
      <h2>实验设计（宽表 CSV）</h2>
      <div class="grid">
        <label>上传宽表 CSV
          <input type="file" name="design_file" accept=".csv,text/csv"></label>
        <label>或粘贴宽表 CSV
          <textarea name="design_csv" rows="5" placeholder="节点编号, 细胞密度, DNA用量, mDNA:mPEI">{_e(form.get('design_csv', ''))}</textarea></label>
      </div>
      <p class="hint">
        宽表表头需能识别「节点编号 / 细胞密度 / DNA用量 / mDNA:mPEI」。
        系统会为每个节点生成当前质粒列表对应的行（1..N），并把第 1 组的批次号按顺序填入。
        节点数量必须与第 1 组批次号数量一致。
      </p>
    </div>

    <h2>1–3 个实验组</h2>
    {_group_rows(form)}

    <button type="submit">{_e(submit_label)}</button>
  </form>
  <template id="plasmid-template">
    <div class="plasmid-row">
      <label>质粒名称 <input name="plasmid_name___INDEX__" required></label>
      <label>目的基因 <input name="plasmid_target___INDEX__"></label>
      <label>母液 µg/µL <input name="plasmid_stock___INDEX__" inputmode="decimal" value="1.0"></label>
      <label>质量比 <input name="plasmid_ratio___INDEX__" inputmode="decimal" value="1"></label>
      <button type="button" class="btn secondary" onclick="removePlasmidRow(this)">移除</button>
    </div>
  </template>
</main>
<script>
let nextPlasmidIndex = {plasmid_count};
function addPlasmidRow() {{
  const template = document.getElementById("plasmid-template");
  const node = template.content.cloneNode(true);
  node.querySelectorAll("[name]").forEach(function (element) {{
    element.name = element.name.replace("__INDEX__", String(nextPlasmidIndex));
  }});
  nextPlasmidIndex += 1;
  document.getElementById("plasmid-rows").appendChild(node);
}}
function removePlasmidRow(button) {{
  const rows = document.querySelectorAll("#plasmid-rows .plasmid-row");
  if (rows.length <= 1) return;
  button.closest(".plasmid-row").remove();
}}
</script>
</body></html>
"""


def render_edit(
    form: dict,
    project_id: int,
    *,
    error: str | None = None,
    home_url: str = "/",
) -> str:
    return render_new(
        form,
        error=error,
        home_url=home_url,
        form_action=f"/projects/{int(project_id)}/edit",
        page_title=f"编辑项目 #{int(project_id)}",
        submit_label="保存并重新生成未执行方案",
        intro=(
            "项目尚未执行，可以修改项目参数和实验组；保存后会重新生成已存在的"
            "方案（批次号、条件与计算）。已执行或已有过程数据的项目不可编辑。"
        ),
        back_url=f"/projects/{int(project_id)}",
        back_label="返回项目",
    )


def render_projects(
    projects: list[dict],
    *,
    message: str | None = None,
    error: str | None = None,
    home_url: str = "/",
) -> str:
    if projects:
        rows = []
        for project in projects:
            project_id = int(project["project_id"])
            executed = int(project.get("executed_plan_count") or 0)
            edit_link = (
                ""
                if executed
                else f'<a class="btn secondary" href="/projects/{project_id}/edit">编辑</a>'
            )
            rows.append(
                "<tr>"
                f"<td>#{project_id}</td>"
                f"<td>{_e(project.get('name'))}</td>"
                f"<td>{_e(project.get('cell_line'))}</td>"
                f"<td>{int(project.get('group_count') or 0)}</td>"
                f"<td>{int(project.get('plan_count') or 0)}</td>"
                f"<td>{'已执行' if executed else '未执行'}</td>"
                f"<td>{_e(project.get('created_at'))}</td>"
                f'<td><a class="btn secondary" href="/projects/{project_id}">查看</a> '
                f"{edit_link}</td>"
                "</tr>"
            )
        table = (
            "<table><thead><tr><th>编号</th><th>项目</th><th>细胞系</th>"
            "<th>实验组</th><th>方案</th><th>状态</th><th>创建时间</th>"
            "<th>操作</th></tr></thead>"
            "<tbody>" + "".join(rows) + "</tbody></table>"
        )
    else:
        table = '<p class="hint">还没有项目。</p>'
    return f"""<!doctype html>
<html lang="zh-CN">
<head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>项目 · SplitMate</title>
<style>{BASE_CSS}</style>
</head>
<body><main>
  <h1>项目</h1>
  <p class="hint">按项目组织多次独立实验；每个项目可含 3 个不同日期的实验组、各自批次号和方案。</p>
  <p class="actions">
    <a class="btn secondary" href="{_e(home_url)}">返回首页</a>
    <a class="btn" href="/projects/new">新建项目</a>
  </p>
  {_banner(message, error)}
  <div class="card">
    <h2>项目列表</h2>
    {table}
  </div>
</main></body></html>
"""


def _design_table(design_rows: list[dict]) -> str:
    if not design_rows:
        return ""
    rows = "".join(
        "<tr>"
        f"<td>{_e(row['label'])}</td>"
        f"<td>{_n(row['target_density'])}</td>"
        f"<td>{_n(row['dna_ug_per_million_cells'])}</td>"
        f"<td>1:{_n(row['pei_dna_mass_ratio'])}</td>"
        "</tr>"
        for row in design_rows
    )
    return (
        "<div class='card'><h2>实验设计</h2>"
        "<table><thead><tr><th>节点</th><th>细胞密度（×10⁶/mL）</th>"
        "<th>总 DNA（µg/10⁶ cells）</th><th>DNA:PEI</th></tr></thead>"
        f"<tbody>{rows}</tbody></table></div>"
    )


def render_detail(
    project: dict,
    groups: list[dict],
    plans: list[dict],
    design_rows: list[dict],
    *,
    message: str | None = None,
    error: str | None = None,
    home_url: str = "/",
    editable: bool = False,
) -> str:
    project_id = int(project["project_id"])
    plans_by_group = {plan.get("group_id"): plan for plan in plans or []}
    group_cards = []
    for group in groups:
        group_id = int(group["group_id"])
        batch_ids = group.get("batch_ids") or []
        batch_range = "-"
        if batch_ids:
            batch_range = batch_ids[0] + (
                f" – {batch_ids[-1]}" if len(batch_ids) > 1 else ""
            )
        plan = plans_by_group.get(group_id)
        if plan:
            action = (
                f'<a class="btn" href="/transfection/plans/{int(plan["plan_id"])}">'
                f'打开方案 #{int(plan["plan_id"])}</a>'
            )
        else:
            action = (
                f'<form method="post" action="/projects/{project_id}/groups/{group_id}/plan">'
                '<button type="submit">生成该组方案</button></form>'
            )
        batch_html = _e(", ".join(batch_ids)) if batch_ids else "-"
        group_cards.append(
            f"""
  <div class="card">
    <h2>第 {int(group.get('group_no') or 0)} 组
      <span class="small">· {_e(group.get('status'))}</span></h2>
    <div class="grid">
      <div><span class="small">计划日期</span><br>{_e(group.get('planned_date')) or "-"}</div>
      <div><span class="small">细胞代次</span><br>{_e(group.get('cell_passage')) or "-"}</div>
      <div><span class="small">培养基批号</span><br>{_e(group.get('media_lot')) or "-"}</div>
      <div><span class="small">摇床</span><br>{_e(group.get('shaker')) or "-"}</div>
      <div><span class="small">批次号数量</span><br>{len(batch_ids)}</div>
      <div><span class="small">批次号</span><br>{_e(batch_range)}</div>
    </div>
    <details><summary>展开全部批次号</summary><p class="small">{batch_html}</p></details>
    <p>{action}</p>
  </div>
"""
        )
    return f"""<!doctype html>
<html lang="zh-CN">
<head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>项目 #{project_id} · {_e(project.get('name'))}</title>
<style>{BASE_CSS}</style>
</head>
<body><main>
  <h1>项目 #{project_id} · {_e(project.get('name'))}</h1>
  <p class="actions">
    <a class="btn secondary" href="/projects">返回项目列表</a>
    <a class="btn secondary" href="/transfection/plans">转染方案</a>
    <a class="btn secondary" href="{_e(home_url)}">返回首页</a>
    {f'<a class="btn" href="/projects/{project_id}/edit">编辑项目</a>' if editable else ''}
  </p>
  {_banner(message, error)}
  <div class="card">
    <h2>项目信息</h2>
    <div class="grid">
      <div><span class="small">细胞系</span><br>{_e(project.get('cell_line'))}</div>
      <div><span class="small">操作人</span><br>{_e(project.get('operator')) or "-"}</div>
      <div><span class="small">容器</span><br>{_e(project.get('vessel_label'))}</div>
      <div><span class="small">细胞悬液</span><br>{_n(project.get('seeded_volume_ml'))} mL/管</div>
      <div><span class="small">复合物</span><br>{_n(project.get('complex_volume_ml'))} mL/{_e("每管" if project.get('complex_volume_mode') == 'per_tube_final' else "条件")}</div>
      <div><span class="small">PEI 母液</span><br>{_n(project.get('pei_stock_mg_per_ml'))} mg/mL</div>
      <div><span class="small">补料/收获</span><br>{_n(project.get('feed_ratio'))} / {_n(project.get('harvest_days'))} D</div>
      <div><span class="small">密度容差</span><br>±{_n(project.get('density_tolerance'))} ×10⁶ cells/mL</div>
    </div>
    {_plasmid_table(project)}
    <p class="small">固定 SOP：{_e(project.get('fixed_sop')) or "-"}</p>
    <p class="small">备注：{_e(project.get('note')) or "-"}</p>
  </div>
  {_design_table(design_rows)}
  {''.join(group_cards)}
</main></body></html>
"""

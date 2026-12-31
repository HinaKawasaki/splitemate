"""基础计数：独立计数，再按「模块 / 项目 / 操作」搜索导入到具体操作。"""
from __future__ import annotations

import datetime as dt
from html import escape as _e
from urllib.parse import urlencode

import functions
from transfection_plan_page import BASE_CSS
from transfection_process_page import PROCESS_STAGE_LABELS, PROCESS_STAGES


COUNT_VERDICT_LABELS = {
    "NORMAL": "正常",
    "WARNING": "警告",
    "ERROR": "错误",
}


def _num(value, digits: int = 4) -> str:
    if value is None or value == "":
        return "-"
    try:
        return f"{float(value):.{digits}g}"
    except (TypeError, ValueError):
        return str(value)


def _pct(value) -> str:
    if value is None or value == "":
        return "-"
    try:
        return f"{float(value) * 100:.2f}%"
    except (TypeError, ValueError):
        return str(value)


def _banner(message: str | None = None, error: str | None = None) -> str:
    if message:
        return f'<div class="banner ok">{_e(message)}</div>'
    if error:
        return f'<div class="banner err">{_e(error)}</div>'
    return ""


def parse_counts(text) -> list[float]:
    raw = str(text or "").replace("，", " ").replace(",", " ").split()
    if not raw:
        raise ValueError("请先填写计数值")
    try:
        counts = [float(item) for item in raw]
    except ValueError:
        raise ValueError("计数值中包含非数字") from None
    if any(value <= 0 for value in counts):
        raise ValueError("计数值必须为正数")
    return counts


def parse_count_form(form) -> dict:
    counts = parse_counts(form.get("raw_counts"))
    measured_at = str(form.get("measured_at") or "").strip()
    if measured_at:
        try:
            measured_at = dt.date.fromisoformat(measured_at).isoformat()
        except ValueError:
            raise ValueError("计数日期格式应为 YYYY-MM-DD") from None
    else:
        measured_at = dt.date.today().isoformat()
    values = {}
    for field, label in (("viability", "活率"), ("diameter", "直径")):
        raw = str(form.get(field) or "").strip()
        if not raw:
            values[field] = None
            continue
        try:
            values[field] = float(raw)
        except ValueError:
            raise ValueError(f"{label}必须是数字：{raw!r}") from None
    return {
        "raw_counts": counts,
        "measured_at": measured_at,
        "batch_id": str(form.get("batch_id") or "").strip(),
        "cell_line": str(form.get("cell_line") or "").strip(),
        "sample_name": str(form.get("sample_name") or "").strip(),
        "viability": values["viability"],
        "diameter": values["diameter"],
        "operator": str(form.get("operator") or "").strip(),
        "note": str(form.get("note") or "").strip(),
    }


def compute_metrics(database, counts: list[float], measured_at: str) -> dict:
    on_date = dt.date.fromisoformat(measured_at)
    config = database.get_process_configs(on_date=on_date)
    thresholds = functions.thresholds_from_config(config)
    ok, message = functions.analyze_reliability(counts, thresholds)
    metrics = functions.reliability_metrics(counts)
    return {
        "avg_density": metrics.get("avg", 0.0),
        "rd": metrics.get("rd"),
        "cv": metrics.get("cv"),
        "range_value": metrics.get("range"),
        "verdict": functions.reliability_level(ok, message).upper(),
        "check_details": message,
    }


def build_targets(database, count: dict, web_home_url: str) -> list[dict]:
    """生成可导入的路径：模块 / 具体项目 / 具体操作。"""
    count_id = int(count["count_id"])
    targets: list[dict] = []
    passage_url = web_home_url.rstrip("/") + "/?" + urlencode(
        {"count_id": count_id, "target": "passage"}
    )
    targets.append(
        {
            "kind": "passage",
            "path": "细胞操作 / 常规传代 / 本次传代",
            "href": passage_url,
        }
    )

    for experiment in database.list_growth_experiments() or []:
        for arm in database.list_growth_arms(int(experiment["experiment_id"])) or []:
            arm_label = arm.get("condition") or arm.get("batch_id") or f'#{arm["arm_id"]}'
            targets.append(
                {
                    "kind": "growth",
                    "path": (
                        f'生长实验 / {experiment.get("name") or experiment["experiment_id"]}'
                        f" / {arm_label}"
                    ),
                    "experiment_id": int(experiment["experiment_id"]),
                    "arm_id": int(arm["arm_id"]),
                    "batch_id": str(arm.get("batch_id") or ""),
                }
            )

    for project in database.list_projects(limit=100) or []:
        project_id = int(project["project_id"])
        project_name = project.get("name") or f"项目 #{project_id}"
        group_rows = database.list_project_groups(project_id) or []
        group_by_id = {int(row["group_id"]): row for row in group_rows}
        for plan_summary in database.list_transfection_plans(
            limit=200, project_id=project_id
        ) or []:
            plan = database.get_transfection_plan(int(plan_summary["plan_id"]))
            if plan is None:
                continue
            group = group_by_id.get(int(plan.get("group_id") or 0)) or {}
            group_no = int(group.get("group_no") or 0)
            group_text = f"第{group_no}组" if group_no else "方案"
            condition_by_id = {
                str(item.get("condition_id") or ""): item
                for item in plan.get("conditions") or []
            }
            for condition in plan.get("conditions") or []:
                condition_id = str(condition.get("condition_id") or "")
                condition_label = condition.get("label") or condition_id
                for stage in PROCESS_STAGES:
                    targets.append(
                        {
                            "kind": "process",
                            "path": (
                                f"转染项目 / {project_name} / {group_text}"
                                f" / {condition_label} / {PROCESS_STAGE_LABELS[stage]}"
                            ),
                            "plan_id": int(plan["plan_id"]),
                            "condition_id": condition_id,
                            "batch_id": str(
                                condition_by_id[condition_id].get("batch_id") or ""
                            ),
                            "stage": stage,
                        }
                    )
    return targets


def _target_card(target: dict, count: dict) -> str:
    path = str(target.get("path") or "")
    date_value = _e(str(count.get("measured_at") or dt.date.today().isoformat()))
    if target.get("kind") == "passage":
        body = (
            f'<a class="btn" target="_blank" rel="noopener" '
            f'href="{_e(target.get("href"))}">打开传代表单（带出计数）</a>'
        )
    elif target.get("kind") == "growth":
        body = (
            '<form method="post" action="/counts/'
            f'{int(count["count_id"])}/import-growth">'
            f'<input type="hidden" name="experiment_id" value="{int(target["experiment_id"])}">'
            f'<input type="hidden" name="arm_id" value="{int(target["arm_id"])}">'
            f'<input type="date" name="measured_at" value="{date_value}">'
            '<button type="submit">导入为生长测量</button></form>'
        )
    else:
        body = (
            '<form method="post" action="/counts/'
            f'{int(count["count_id"])}/import-process">'
            f'<input type="hidden" name="plan_id" value="{int(target["plan_id"])}">'
            f'<input type="hidden" name="condition_id" value="{_e(target["condition_id"])}">'
            f'<input type="hidden" name="stage" value="{_e(target["stage"])}">'
            f'<input type="date" name="measured_at" value="{date_value}">'
            '<button type="submit">导入为过程测量</button></form>'
        )
    return (
        f'<div class="count-target" data-path="{_e(path)}">'
        f'<div class="target-path">{_e(path)}</div>{body}</div>'
    )


def render_list(
    counts: list[dict],
    batches: list[dict],
    *,
    message: str | None = None,
    error: str | None = None,
    home_url: str = "/",
) -> str:
    batch_options = "".join(
        f'<option value="{_e(batch.get("batch_id"))}">'
        f'{_e(batch.get("batch_id"))} · {_e(batch.get("cell_line"))}'
        f' · P{batch.get("passage")}</option>'
        for batch in batches or []
    )
    rows = "".join(
        "<tr>"
        f"<td>#{int(row['count_id'])}</td>"
        f"<td>{_e(row.get('sample_name')) or '-'}</td>"
        f"<td>{_e(row.get('batch_id')) or '-'}</td>"
        f"<td>{_num(row.get('avg_density'))} ×10⁶/mL</td>"
        f"<td>{_e(COUNT_VERDICT_LABELS.get(str(row.get('verdict')), row.get('verdict')))}</td>"
        f"<td>{_e(row.get('measured_at'))}</td>"
        f'<td><a class="btn secondary" href="/counts/{int(row["count_id"])}">打开 / 导入</a></td>'
        "</tr>"
        for row in counts or []
    )
    existing = (
        "<table><thead><tr><th>编号</th><th>样品</th><th>来源批次</th>"
        "<th>平均密度</th><th>判定</th><th>日期</th><th>操作</th></tr></thead>"
        f"<tbody>{rows}</tbody></table>"
        if counts
        else '<p class="hint">还没有基础计数。先做一次计数。</p>'
    )
    return f"""<!doctype html>
<html lang="zh-CN">
<head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>基础计数 · SplitMate</title>
<style>{BASE_CSS}</style>
</head>
<body><main>
  <h1>基础计数</h1>
  <p class="hint">先独立计数并保存；随后打开这条计数，可以按“模块 / 项目 / 操作”
    搜索目标操作并导入。常规传代会带出计数到主界面，生长实验/转染过程会直接写入测量。</p>
  <p class="actions">
    <a class="btn secondary" href="{_e(home_url)}">返回首页</a>
    <a class="btn secondary" href="/projects">项目</a>
    <a class="btn secondary" href="/transfection/plans">转染方案</a>
  </p>
  {_banner(message, error)}
  <div class="card">
    <h2>新增一次基础计数</h2>
    <form method="post" action="/counts">
      <div class="grid">
        <label>计数结果（空格/逗号分隔，单位 10⁶ cells/mL）
          <textarea name="raw_counts" rows="2" placeholder="如 2.45 2.50 2.40 2.48"></textarea></label>
        <label>计数日期
          <input type="date" name="measured_at" value="{dt.date.today().isoformat()}"></label>
        <label>来源批次（可选）
          <select name="batch_id"><option value="">（不绑定批次）</option>{batch_options}</select></label>
        <label>细胞系（可选）
          <input name="cell_line" placeholder="如 CHO"></label>
        <label>样品名（可选）
          <input name="sample_name" placeholder="如 第1组 N01"></label>
        <label>活率（%，可选）
          <input name="viability" inputmode="decimal"></label>
        <label>直径（µm，可选）
          <input name="diameter" inputmode="decimal"></label>
        <label>操作人
          <input name="operator"></label>
        <label>备注
          <input name="note"></label>
      </div>
      <button type="submit">计算并保存基础计数</button>
    </form>
  </div>
  <div class="card">
    <h2>最近的基础计数</h2>
    {existing}
  </div>
</main></body></html>
"""


def render_detail(
    count: dict,
    targets: list[dict],
    *,
    message: str | None = None,
    error: str | None = None,
) -> str:
    count_id = int(count["count_id"])
    raw_text = " ".join(_num(value) for value in count.get("raw_counts") or [])
    targets_html = "".join(_target_card(target, count) for target in targets or [])
    verdict = COUNT_VERDICT_LABELS.get(
        str(count.get("verdict")), str(count.get("verdict") or "-")
    )
    return f"""<!doctype html>
<html lang="zh-CN">
<head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>基础计数 #{count_id} · SplitMate</title>
<style>
{BASE_CSS}
.count-target {{ border: 1px solid #ddd; border-radius: 8px; padding: 10px;
  margin: 8px 0; display: flex; flex-wrap: wrap; gap: 10px; align-items: center;
  justify-content: space-between; }}
.count-target .target-path {{ font-weight: 600; }}
.count-target form {{ display: flex; gap: 6px; align-items: center; flex-wrap: wrap; }}
</style>
</head>
<body><main>
  <h1>基础计数 #{count_id}</h1>
  <p class="actions">
    <a class="btn secondary" href="/counts">返回基础计数</a>
    <a class="btn secondary" href="/projects">项目</a>
    <a class="btn secondary" href="/transfection/plans">转染方案</a>
  </p>
  {_banner(message, error)}
  <div class="card">
    <h2>计数结果</h2>
    <div class="grid">
      <div><span class="small">平均密度</span><br>{_num(count.get('avg_density'))} ×10⁶ cells/mL</div>
      <div><span class="small">判定</span><br>{_e(verdict)}</div>
      <div><span class="small">RD</span><br>{_pct(count.get('rd'))}</div>
      <div><span class="small">CV</span><br>{_pct(count.get('cv'))}</div>
      <div><span class="small">范围</span><br>{_num(count.get('range_value'))}</div>
      <div><span class="small">日期</span><br>{_e(count.get('measured_at'))}</div>
      <div><span class="small">来源批次</span><br>{_e(count.get('batch_id')) or '-'}</div>
      <div><span class="small">细胞系</span><br>{_e(count.get('cell_line')) or '-'}</div>
      <div><span class="small">样品</span><br>{_e(count.get('sample_name')) or '-'}</div>
      <div><span class="small">活率 / 直径</span><br>{_num(count.get('viability'))}% / {_num(count.get('diameter'))} µm</div>
    </div>
    <p class="small">原始计数：{_e(raw_text) or '-'}</p>
    <p class="hint">{_e(count.get('check_details')) or ''}</p>
    <p class="small">备注：{_e(count.get('note')) or '-'}</p>
  </div>

  <div class="card">
    <h2>搜索并导入具体操作</h2>
    <p class="hint">路径格式：模块 / 具体项目 / 具体操作。输入关键字过滤后，点对应的导入按钮。</p>
    <label>搜索
      <input id="target-search" placeholder="如 传代、生长实验名、CHO、第1组、D1"
             oninput="filterCountTargets()"></label>
    <div id="target-list">{targets_html}</div>
  </div>
</main>
<script>
function filterCountTargets() {{
  var q = (document.getElementById("target-search").value || "").toLowerCase();
  document.querySelectorAll(".count-target").forEach(function (el) {{
    var path = (el.getAttribute("data-path") || "").toLowerCase();
    el.style.display = path.indexOf(q) >= 0 ? "" : "none";
  }});
}}
</script>
</body></html>
"""

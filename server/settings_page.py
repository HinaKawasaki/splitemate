"""工艺设置页的 HTML 渲染。

刻意做成不依赖前端框架的单页表单：实验员在培养间用手机打开就能改，
不需要装客户端，也不需要开发者到场。
"""
from __future__ import annotations

from html import escape
from string import Template

from page_links import api_base_url

WEEKDAYS = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")

TEMPLATE = Template(
    """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>SplitMate 工艺设置</title>
<style>
  :root { color-scheme: light dark; }
  body { font-family: system-ui, -apple-system, "Segoe UI", sans-serif;
         max-width: 640px; margin: 0 auto; padding: 16px; line-height: 1.5; }
  h1 { font-size: 1.4rem; margin: 0 0 4px; }
  h2 { font-size: 1.1rem; margin: 28px 0 8px; }
  .hint { color: #666; font-size: .85rem; margin: 4px 0 12px; }
  fieldset { border: 1px solid #ccc; border-radius: 8px; margin: 0 0 16px; padding: 12px; }
  legend { padding: 0 6px; font-weight: 600; font-size: .95rem; }
  .grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 10px; }
  label { display: flex; flex-direction: column; font-size: .85rem; gap: 4px; }
  input, select { padding: 8px; font-size: 1rem; border: 1px solid #bbb; border-radius: 6px; width: 100%;
          box-sizing: border-box; }
  button { padding: 12px 20px; font-size: 1rem; border: 0; border-radius: 8px;
           background: #1a73e8; color: #fff; width: 100%; }
  button:active { opacity: .8; }
  .banner { padding: 10px 12px; border-radius: 8px; margin: 12px 0; font-size: .9rem; }
  .ok { background: #e6f4ea; color: #137333; }
  .err { background: #fce8e6; color: #a50e0e; }
  table { width: 100%; border-collapse: collapse; font-size: .8rem; }
  th, td { text-align: left; padding: 4px 6px; border-bottom: 1px solid #e0e0e0; }
  code { font-size: .8rem; }
  a { color: #1a73e8; }
</style>
</head>
<body>
  <h1>工艺设置</h1>
<p class="hint">
  这里改的是<b>工艺参数</b>，会影响之后的传代配方计算。
  打印机 DPI、标签尺寸、字体属于设备参数，需改服务器上的 <code>config.toml</code>。
</p>
$banner
$preview

<form method="post" action="/settings">
  <fieldset>
    <legend>接种密度 C2（×10⁶ cells/mL）</legend>
    <p class="hint">留空表示该天沿用「默认」值。周末通常留空。</p>
    <div class="grid">
$weekday_fields
      <label>默认<input name="seeding.c2.default" inputmode="decimal" value="$c2_default"></label>
    </div>
  </fieldset>

  <fieldset>
    <legend>QC 阈值（相对偏差 RD / 变异系数 CV）</legend>
    <div class="grid">
      <label>RD 正常上限<input name="qc.rd.normal" inputmode="decimal" value="$rd_normal"></label>
      <label>RD 警告上限<input name="qc.rd.warn" inputmode="decimal" value="$rd_warn"></label>
      <label>CV 正常上限<input name="qc.cv.normal" inputmode="decimal" value="$cv_normal"></label>
      <label>CV 警告上限<input name="qc.cv.warn" inputmode="decimal" value="$cv_warn"></label>
      <label>统计复核 CI 半宽上限<input name="qc.ci.halfwidth" inputmode="decimal" value="$ci_halfwidth"></label>
    </div>
  </fieldset>

  <fieldset>
    <legend>批次编号</legend>
    <label>模板
      <input name="batch.id_template" value="$batch_template">
    </label>
    <p class="hint">
      可用占位符：<code>{type}</code> <code>{cell_line}</code> <code>{passage}</code>
      <code>{date}</code> <code>{yy}</code> <code>{mm}</code> <code>{dd}</code>
      <code>{seq:02d}</code> <code>{operator}</code>
    </p>
    <label>默认培养类型（填进 {type}）
      <input name="batch.default_type" value="$batch_default_type">
    </label>
  </fieldset>

  <fieldset>
    <legend>转染 DNA/PEI 默认参数</legend>
    <p class="hint">
      这些值用于预填「转染用量」计算器，计算时仍可临时修改；不会自动写入转染记录。
      PEI:DNA 是质量比（PEI µg / DNA µg），例如 2 表示 1:2。
    </p>
    <div class="grid">
      <label>容器/板型<input name="transfection.vessel_label" value="$tx_vessel_label"></label>
      <label>每孔 DNA（µg）$tx_dna_ug</label>
      <label>DNA 母液（µg/µL）$tx_dna_stock</label>
      <label>PEI 母液（mg/mL）$tx_pei_stock</label>
      <label>PEI:DNA 质量比$tx_pei_ratio</label>
      <label>每孔复合物体积（mL）$tx_complex_volume</label>
      <label>复合物体积口径
        <select name="transfection.complex_volume_mode">$tx_complex_mode_options</select>
      </label>
      <label>DNA 管稀释液比例（%）$tx_diluent_share</label>
      <label>移液下限（µL）$tx_min_pipette</label>
      <label>损耗余量（%）$tx_overage</label>
    </div>
    <p class="hint">
      「最终总体积」= 每孔混合后的总体积，已包含 DNA/PEI 本身体积；
      「每管稀释液」= DNA 管与 PEI 管各加的稀释液体积（两者相加）。
      稀释液按「DNA 管比例」拆分，默认各一半。母液用量低于移液下限时，
      计算器会给出预稀释建议；移液下限默认 1 µL。
    </p>
  </fieldset>

  <fieldset>
    <legend>生效信息</legend>
    <div class="grid">
      <label>生效日期<input type="date" name="effective_from" value="$on_date"></label>
      <label>操作人<input name="updated_by" value="$operator" placeholder="改的人留个名字"></label>
    </div>
    <p class="hint">从该日期起生效；更早日期的记录仍按当时的配置计算。</p>
  </fieldset>

  <button type="submit">保存</button>
</form>

<h2>最近变更</h2>
$recent_table

<p class="hint"><a href="$home_url">返回首页</a> · <a href="/transfection/plans">转染实验方案</a> · <a href="$api_base/api/health">健康检查</a></p>
</body>
</html>
"""
)


def _input(name: str, value: str) -> str:
    return (
        f'<input name="{escape(name)}" inputmode="decimal" '
        f'value="{escape(str(value or ""))}">'
    )


def render(
    *,
    config: dict,
    recent: list[dict],
    on_date: str,
    operator: str = "",
    preview: dict | None = None,
    message: str | None = None,
    error: str | None = None,
    home_url: str = "/",
) -> str:
    weekday_fields = "\n".join(
        f'      <label>{WEEKDAYS[index - 1]}'
        f"{_input(f'seeding.c2.{index}', config.get(f'seeding.c2.{index}', ''))}</label>"
        for index in range(1, 8)
    )

    if recent:
        rows = "\n".join(
            "<tr><td>{}</td><td>{}</td><td>{}</td><td>{}</td></tr>".format(
                escape(str(item.get("key", ""))),
                escape(str(item.get("value", ""))),
                escape(str(item.get("effective_from", ""))),
                escape(str(item.get("updated_by", ""))),
            )
            for item in recent
        )
        recent_table = (
            "<table><tr><th>键</th><th>值</th><th>生效日期</th><th>操作人</th></tr>"
            f"{rows}</table>"
        )
    else:
        recent_table = '<p class="hint">还没有人工修改记录。</p>'

    banner = ""
    if message:
        banner = f'<div class="banner ok">{escape(message)}</div>'
    elif error:
        banner = f'<div class="banner err">{escape(error)}</div>'

    current_mode = str(
        config.get("transfection.complex_volume_mode") or "final"
    ).strip()
    tx_complex_mode_options = "\n".join(
        f'<option value="{key}"'
        f'{" selected" if current_mode == key else ""}>{label}</option>'
        for key, label in (
            ("final", "最终总体积（含 DNA/PEI）"),
            ("per_tube", "每管各加的稀释液"),
            ("per_tube_final", "每管最终体积（含母液）"),
        )
    )

    preview = preview or {}
    preview_text = escape(str(preview.get("text") or "暂无预览"))
    preview_html = (
        "<fieldset>"
        "<legend>生效预览</legend>"
        f'<p class="hint">{preview_text}</p>'
        "</fieldset>"
    )

    return TEMPLATE.safe_substitute(
        banner=banner,
        preview=preview_html,
        weekday_fields=weekday_fields,
        c2_default=escape(str(config.get("seeding.c2.default", ""))),
        rd_normal=escape(str(config.get("qc.rd.normal", ""))),
        rd_warn=escape(str(config.get("qc.rd.warn", ""))),
        cv_normal=escape(str(config.get("qc.cv.normal", ""))),
        cv_warn=escape(str(config.get("qc.cv.warn", ""))),
        ci_halfwidth=escape(str(config.get("qc.ci.halfwidth", "0.15"))),
        batch_template=escape(str(config.get("batch.id_template", ""))),
        batch_default_type=escape(str(config.get("batch.default_type", ""))),
        tx_vessel_label=escape(str(config.get("transfection.vessel_label", ""))),
        tx_dna_ug=_input(
            "transfection.dna_ug_per_vessel",
            config.get("transfection.dna_ug_per_vessel", ""),
        ),
        tx_dna_stock=_input(
            "transfection.dna_stock_ug_per_ul",
            config.get("transfection.dna_stock_ug_per_ul", ""),
        ),
        tx_pei_stock=_input(
            "transfection.pei_stock_mg_per_ml",
            config.get("transfection.pei_stock_mg_per_ml", ""),
        ),
        tx_pei_ratio=_input(
            "transfection.pei_dna_mass_ratio",
            config.get("transfection.pei_dna_mass_ratio", ""),
        ),
        tx_complex_volume=_input(
            "transfection.complex_volume_ml",
            config.get("transfection.complex_volume_ml", ""),
        ),
        tx_complex_mode_options=tx_complex_mode_options,
        tx_diluent_share=_input(
            "transfection.dna_diluent_share_percent",
            config.get("transfection.dna_diluent_share_percent", ""),
        ),
        tx_min_pipette=_input(
            "transfection.min_pipette_volume_ul",
            config.get("transfection.min_pipette_volume_ul", ""),
        ),
        tx_overage=_input(
            "transfection.overage_percent",
            config.get("transfection.overage_percent", ""),
        ),
        on_date=escape(on_date),
        operator=escape(operator),
        recent_table=recent_table,
        home_url=escape(home_url),
        api_base=escape(api_base_url()),
    )

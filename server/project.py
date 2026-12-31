"""CHO 瞬转项目：项目、实验组、批次号与宽表设计导入。

项目层把「多次独立实验」组织在一起：同一项目下可以有 3 组不同日期、
不同代次/培养基/摇床的实验；每组有自己的批次号和设计条件。
设计表使用宽表（节点编号、细胞密度、DNA 用量、DNA:PEI 比例），
项目默认值负责 10 mL 生物反应管、双质粒 1:1、每管 0.5 mL 等信息。
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import re

import transfection_plan


class ProjectInputError(ValueError):
    """项目表单或宽表设计不合法。"""


DEFAULT_FIXED_SOP = (
    "转染前 24 h 传代种子液；转染当日计数并调整到目标密度；"
    "复合物：DNA 管 0.5 mL（DNA+稀释液）、PEI 管 0.5 mL（PEI+稀释液），"
    "DNA 加入 PEI，室温静置 12 min；转染后 37°C 培养，不稀释；"
    "转染后 24 h 补料 1/10 总体积；转染后 7 D 收获。"
)

def generate_batch_ids(prefix: str, count: int) -> list[str]:
    prefix = str(prefix or "").strip().rstrip("-")
    if not prefix:
        return []
    if count < 1:
        return []
    if count > 200:
        raise ProjectInputError("每组批次号最多 200 个")
    return [f"{prefix}-{index}" for index in range(1, int(count) + 1)]


def project_form_defaults() -> dict:
    """新建项目页的通用默认值；具体项目（如 CHO）作为数据记录。"""
    today = dt.date.today().isoformat()
    return {
        "name": "",
        "cell_line": "",
        "operator": "",
        "note": "",
        "vessel_type": "plate",
        "vessel_label": "6 孔板",
        "seeded_volume_ml": "2",
        "medium_volume_ml": "2",
        "vessels_per_condition": "1",
        "complex_volume_ml": "0.2",
        "complex_volume_mode": "final",
        "dna_stock_a_ug_per_ul": "1.0",
        "dna_stock_b_ug_per_ul": "1.0",
        "pei_stock_mg_per_ml": "1.0",
        "plasmid_a_name": "质粒A",
        "plasmid_a_target": "",
        "plasmid_b_name": "质粒B",
        "plasmid_b_target": "",
        "dna_mass_ratio_a": "1",
        "dna_mass_ratio_b": "1",
        "feed_ratio": "0.1",
        "harvest_days": "7",
        "density_tolerance": "0.1",
        "fixed_sop": "",
        "design_csv": "",
        "group_1_date": today,
        "group_1_prefix": f"PRJ-{today.replace('-', '')}",
        "group_1_count": "1",
        "group_1_passage": "",
        "group_1_media_lot": "",
        "group_1_shaker": "",
        "group_1_status": "ACTIVE",
        "group_2_date": "",
        "group_2_prefix": "",
        "group_2_count": "",
        "group_2_passage": "",
        "group_2_media_lot": "",
        "group_2_shaker": "",
        "group_2_status": "PLANNED",
        "group_3_date": "",
        "group_3_prefix": "",
        "group_3_count": "",
        "group_3_passage": "",
        "group_3_media_lot": "",
        "group_3_shaker": "",
        "group_3_status": "PLANNED",
    }


def _text(value, label: str, max_len: int, *, optional: bool = True) -> str:
    text = str(value or "").strip()
    if not text and not optional:
        raise ProjectInputError(f"缺少{label}")
    if len(text) > max_len:
        raise ProjectInputError(f"{label}不能超过 {max_len} 个字符")
    return text


def _number(
    value,
    label: str,
    *,
    minimum: float | None = None,
    maximum: float | None = None,
    exclusive_min: bool = False,
    optional: bool = False,
):
    if value is None or (isinstance(value, str) and not value.strip()):
        if optional:
            return None
        raise ProjectInputError(f"缺少{label}")
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ProjectInputError(f"{label}必须是数字：{value!r}") from None
    if number != number:
        raise ProjectInputError(f"{label}必须是有效数字")
    if minimum is not None:
        if exclusive_min and number <= minimum:
            raise ProjectInputError(f"{label}必须大于 {minimum:g}")
        if not exclusive_min and number < minimum:
            raise ProjectInputError(f"{label}不能小于 {minimum:g}")
    if maximum is not None and number > maximum:
        raise ProjectInputError(f"{label}不能大于 {maximum:g}")
    return number


def _split_batch_ids(value) -> list[str]:
    text = str(value or "").replace("\r", "\n")
    text = text.replace(",", "\n").replace("，", "\n").replace(";", "\n")
    ids: list[str] = []
    seen: set[str] = set()
    for token in text.replace("\n", " ").split():
        token = token.strip()
        if not token or token in seen:
            continue
        ids.append(token)
        seen.add(token)
    if len(ids) > 200:
        raise ProjectInputError("每组批次号最多 200 个")
    return ids


def _parse_plasmids(form: dict) -> list[dict]:
    """读取动态质粒行；兼容旧的 A/B 字段。"""
    indices = sorted(
        {
            int(match.group(1))
            for key in form.keys()
            for match in [re.match(r"plasmid_name_(\d+)$", str(key))]
            if match
        }
    )
    plasmids = []
    if indices:
        for index in indices[:20]:
            name_raw = str(form.get(f"plasmid_name_{index}") or "").strip()
            target_raw = str(form.get(f"plasmid_target_{index}") or "").strip()
            stock_raw = str(form.get(f"plasmid_stock_{index}") or "").strip()
            ratio_raw = str(form.get(f"plasmid_ratio_{index}") or "").strip()
            if not (name_raw or target_raw or stock_raw or ratio_raw):
                continue
            if not name_raw:
                raise ProjectInputError(f"第 {index + 1} 个质粒缺少名称")
            plasmids.append(
                {
                    "name": _text(name_raw, "质粒名称", 80, optional=False),
                    "target": _text(target_raw, "质粒目的基因", 120),
                    "dna_stock_ug_per_ul": _number(
                        stock_raw or "1.0",
                        f"第 {index + 1} 个质粒母液浓度",
                        minimum=0,
                        exclusive_min=True,
                    ),
                    "mass_ratio": _number(
                        ratio_raw or "1",
                        f"第 {index + 1} 个质粒质量比",
                        minimum=0,
                        exclusive_min=True,
                    ),
                }
            )
    provided = form.get("plasmids")
    if not plasmids and isinstance(provided, list):
        for index, item in enumerate(provided[:20], start=1):
            if not isinstance(item, dict):
                continue
            name_raw = str(item.get("name") or "").strip()
            if not name_raw:
                continue
            plasmids.append(
                {
                    "name": _text(name_raw, "质粒名称", 80, optional=False),
                    "target": _text(item.get("target"), "质粒目的基因", 120),
                    "dna_stock_ug_per_ul": _number(
                        item.get("dna_stock_ug_per_ul") or "1.0",
                        f"第 {index} 个质粒母液浓度",
                        minimum=0,
                        exclusive_min=True,
                    ),
                    "mass_ratio": _number(
                        item.get("mass_ratio") or "1",
                        f"第 {index} 个质粒质量比",
                        minimum=0,
                        exclusive_min=True,
                    ),
                }
            )
    if not plasmids:
        for prefix in ("a", "b"):
            name_raw = str(form.get(f"plasmid_{prefix}_name") or "").strip()
            if not name_raw:
                continue
            plasmids.append(
                {
                    "name": _text(name_raw, "质粒名称", 80, optional=False),
                    "target": _text(
                        form.get(f"plasmid_{prefix}_target"), "质粒目的基因", 120
                    ),
                    "dna_stock_ug_per_ul": _number(
                        form.get(f"dna_stock_{prefix}_ug_per_ul") or "1.0",
                        f"质粒{prefix.upper()}母液浓度",
                        minimum=0,
                        exclusive_min=True,
                    ),
                    "mass_ratio": _number(
                        form.get(f"dna_mass_ratio_{prefix}") or "1",
                        f"质粒{prefix.upper()}质量比",
                        minimum=0,
                        exclusive_min=True,
                    ),
                }
            )
    if not plasmids:
        raise ProjectInputError("至少需要 1 个质粒组分")
    return plasmids


def parse_project_form(form: dict) -> tuple[dict, list[dict]]:
    """把“新建项目”表单转成项目字段与 1–3 个实验组。"""
    name = _text(form.get("name"), "项目名称", 120, optional=False)
    cell_line = _text(form.get("cell_line"), "细胞系", 80, optional=False)
    vessel_type = _text(form.get("vessel_type") or "tube", "容器类型", 20).lower()
    if vessel_type not in ("plate", "tube"):
        raise ProjectInputError("容器类型只能是 plate 或 tube")
    vessel_label = _text(
        form.get("vessel_label") or ("生物反应管" if vessel_type == "tube" else "孔板"),
        "容器名称",
        60,
    )
    complex_mode = _text(
        form.get("complex_volume_mode") or "per_tube_final",
        "复合物体积口径",
        20,
    ).lower()
    if complex_mode not in ("final", "per_tube", "per_tube_final"):
        raise ProjectInputError(
            "复合物体积口径只能是 final、per_tube 或 per_tube_final"
        )
    plasmids = _parse_plasmids(form)
    first = plasmids[0]
    second = plasmids[1] if len(plasmids) > 1 else {}
    project = {
        "name": name,
        "cell_line": cell_line,
        "operator": _text(form.get("operator"), "操作人", 80),
        "note": _text(form.get("note"), "项目备注", 1000),
        "design_csv": str(form.get("design_csv") or ""),
        "vessel_type": vessel_type,
        "vessel_label": vessel_label,
        "seeded_volume_ml": _number(
            form.get("seeded_volume_ml") or "10",
            "每管细胞悬液体积",
            minimum=0,
            exclusive_min=True,
        ),
        "medium_volume_ml": _number(
            form.get("medium_volume_ml") or "0",
            "每管宿主培养基体积",
            minimum=0,
        ),
        "vessels_per_condition": int(
            _number(
                form.get("vessels_per_condition") or "1",
                "每条件管数",
                minimum=0,
                exclusive_min=True,
            )
        ),
        "complex_volume_ml": _number(
            form.get("complex_volume_ml") or "0.5",
            "复合物体积",
            minimum=0,
            exclusive_min=True,
        ),
        "complex_volume_mode": complex_mode,
        "dna_stock_a_ug_per_ul": first["dna_stock_ug_per_ul"],
        "dna_stock_b_ug_per_ul": second.get("dna_stock_ug_per_ul") or 1.0,
        "pei_stock_mg_per_ml": _number(
            form.get("pei_stock_mg_per_ml") or "1.0",
            "PEI 母液浓度",
            minimum=0,
            exclusive_min=True,
        ),
        "dna_mass_ratio_a": first["mass_ratio"],
        "dna_mass_ratio_b": second.get("mass_ratio") or 1.0,
        "plasmid_a_name": first["name"],
        "plasmid_a_target": first["target"],
        "plasmid_b_name": second.get("name") or "",
        "plasmid_b_target": second.get("target") or "",
        "plasmids": plasmids,
        "feed_ratio": _number(
            form.get("feed_ratio") or "0.1",
            "补料比例",
            minimum=0,
            maximum=1,
        ),
        "harvest_days": _number(
            form.get("harvest_days") or "7",
            "收获天数",
            minimum=0,
        ),
        "density_tolerance": _number(
            form.get("density_tolerance") or "0.1",
            "密度容差",
            minimum=0,
            exclusive_min=True,
        ),
        "fixed_sop": _text(form.get("fixed_sop"), "固定 SOP", 2000),
    }
    groups = []
    for group_no in (1, 2, 3):
        prefix = _text(form.get(f"group_{group_no}_prefix"), "批次前缀", 80)
        count_text = str(form.get(f"group_{group_no}_count") or "").strip()
        if not prefix and not count_text:
            continue
        if not prefix:
            raise ProjectInputError(f"第 {group_no} 组缺少批次前缀")
        if not count_text:
            raise ProjectInputError(f"第 {group_no} 组缺少批次号数量")
        count = int(
            _number(
                count_text,
                f"第 {group_no} 组批次号数量",
                minimum=0,
                exclusive_min=True,
            )
        )
        batch_ids = generate_batch_ids(prefix, count)
        planned_date = _text(
            form.get(f"group_{group_no}_date")
            or dt.date.today().isoformat(),
            "计划日期",
            40,
            optional=False,
        )
        groups.append(
            {
                "group_no": group_no,
                "planned_date": planned_date,
                "batch_prefix": prefix,
                "batch_ids": batch_ids,
                "cell_passage": _text(form.get(f"group_{group_no}_passage"), "细胞代次", 80),
                "media_lot": _text(form.get(f"group_{group_no}_media_lot"), "培养基批号", 80),
                "shaker": _text(form.get(f"group_{group_no}_shaker"), "摇床", 80),
                "status": _text(
                    form.get(f"group_{group_no}_status")
                    or ("ACTIVE" if group_no == 1 else "PLANNED"),
                    "组状态",
                    20,
                ).upper(),
                "note": "",
            }
        )
    if not groups:
        raise ProjectInputError("至少需要 1 个实验组")

    design_csv = project["design_csv"]
    if design_csv.strip():
        rows = parse_design_csv(design_csv)
        first_group = groups[0]
        if len(first_group["batch_ids"]) != len(rows):
            raise ProjectInputError(
                f"第 1 组批次号数量为 {len(first_group['batch_ids'])}，"
                f"设计表有 {len(rows)} 个条件，请保持一致"
            )
    return project, groups


def _find_column(headers: list[str], predicate) -> str | None:
    for header in headers:
        if predicate(str(header or "")):
            return str(header)
    return None


def parse_design_csv(csv_text: str) -> list[dict]:
    """解析宽表设计（节点编号、细胞密度、DNA用量、mDNA:mPEI）。"""
    text = str(csv_text or "").lstrip("\ufeff")
    if not text.strip():
        raise ProjectInputError("设计表 CSV 为空")
    delimiter = transfection_plan._detect_delimiter(text)
    reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
    headers = [str(name or "").strip().lstrip("\ufeff") for name in (reader.fieldnames or [])]
    reader.fieldnames = headers
    if not headers:
        raise ProjectInputError("设计表缺少表头")
    node_key = _find_column(
        headers,
        lambda h: "节点" in h
        or h.lower() in ("condition_id", "node", "condition")
        or "condition_id" in h.lower(),
    )
    density_key = _find_column(
        headers,
        lambda h: "细胞密度" in h or "target_density" in h.lower(),
    )
    dose_key = _find_column(
        headers,
        lambda h: "DNA用量" in h or "dna_ug_per_million_cells" in h.lower(),
    )
    ratio_key = _find_column(
        headers,
        lambda h: "m_{DNA}" in h
        or "m_dna" in h.lower()
        or "dna:pei" in h.lower()
        or ("pei" in h.lower() and ":" in h),
    )
    missing = [
        name
        for name, key in (
            ("节点编号", node_key),
            ("细胞密度", density_key),
            ("DNA用量", dose_key),
            ("mDNA:mPEI", ratio_key),
        )
        if key is None
    ]
    if missing:
        raise ProjectInputError(
            "设计表缺少列：" + "、".join(missing)
            + "；宽表表头需能识别节点编号/细胞密度/DNA用量/mDNA:mPEI"
        )
    rows = []
    seen_ids: set[str] = set()
    for row_number, raw in enumerate(reader, start=2):
        if not any(str(value or "").strip() for value in raw.values()):
            continue
        node = _text(raw.get(node_key), f"第 {row_number} 行节点编号", 80, optional=False)
        density = _number(
            raw.get(density_key),
            f"第 {row_number} 行细胞密度",
            minimum=0,
            exclusive_min=True,
        )
        dose = _number(
            raw.get(dose_key),
            f"第 {row_number} 行 DNA 用量",
            minimum=0,
            exclusive_min=True,
        )
        ratio_text = _text(
            raw.get(ratio_key), f"第 {row_number} 行 DNA:PEI 比例", 40, optional=False
        ).replace("：", ":")
        parts = ratio_text.split(":")
        if len(parts) != 2:
            raise ProjectInputError(
                f"第 {row_number} 行 DNA:PEI 比例应为 1:3 这种格式：{ratio_text!r}"
            )
        dna_part = _number(parts[0], f"第 {row_number} 行比例左值", minimum=0, exclusive_min=True)
        pei_part = _number(parts[1], f"第 {row_number} 行比例右值", minimum=0, exclusive_min=True)
        condition_id = f"N{int(node):02d}" if str(node).isdigit() else node
        if condition_id in seen_ids:
            raise ProjectInputError(f"设计表节点编号重复：{node}")
        seen_ids.add(condition_id)
        rows.append(
            {
                "condition_id": condition_id,
                "label": str(node).strip(),
                "target_density": density,
                "dna_ug_per_million_cells": dose,
                "pei_dna_mass_ratio": pei_part / dna_part,
            }
        )
    if not rows:
        raise ProjectInputError("设计表没有数据行")
    if len(rows) > transfection_plan.MAX_CONDITIONS:
        raise ProjectInputError(
            f"设计表条件数量超过上限 {transfection_plan.MAX_CONDITIONS}"
        )
    return rows


def build_plan_from_project(project: dict, group: dict) -> dict:
    """用项目默认值 + 第 N 组批次号 + 宽表设计生成可落库的方案。"""
    design_rows = parse_design_csv(project.get("design_csv") or "")
    batch_ids = list(group.get("batch_ids") or [])
    if len(batch_ids) != len(design_rows):
        raise ProjectInputError(
            f"第 {group.get('group_no')} 组有 {len(batch_ids)} 个批次号，"
            f"设计表有 {len(design_rows)} 个条件，请保持一致"
        )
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
        raise ProjectInputError("项目至少需要 1 个质粒组分")
    total_ratio = sum(float(item.get("mass_ratio") or 0) for item in plasmids)
    if total_ratio <= 0:
        raise ProjectInputError("质粒质量比之和必须大于 0")
    header = list(transfection_plan.CSV_COLUMNS)
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=header, lineterminator="\n")
    writer.writeheader()
    for index, design in enumerate(design_rows):
        common = {
            "condition_id": design["condition_id"],
            "condition_label": design["label"],
            "batch_id": batch_ids[index],
            "cell_line": project["cell_line"],
            "target_density_x1e6_per_ml": f"{design['target_density']:g}",
            "seeded_volume_ml": f"{float(project['seeded_volume_ml']):g}",
            "medium_volume_ml": f"{float(project['medium_volume_ml']):g}",
            "wells": str(int(project["vessels_per_condition"])),
            "complex_volume_ml": f"{float(project['complex_volume_ml']):g}",
            "complex_volume_mode": project["complex_volume_mode"],
            "dna_diluent_share_percent": "50",
            "pei_stock_mg_per_ml": f"{float(project['pei_stock_mg_per_ml']):g}",
            "pei_dna_mass_ratio": f"{design['pei_dna_mass_ratio']:g}",
            "overage_percent": "0",
            "min_pipette_volume_ul": "1.0",
            "adjust_density": "是",
            "condition_note": "",
            "plasmid_note": "",
        }
        for plasmid in plasmids:
            share = float(plasmid.get("mass_ratio") or 0) / total_ratio
            writer.writerow(
                {
                    **common,
                    "plasmid_name": str(plasmid.get("name") or ""),
                    "target_gene": str(plasmid.get("target") or ""),
                    "dna_ug_per_million_cells": (
                        f"{design['dna_ug_per_million_cells'] * share:g}"
                    ),
                    "dna_stock_ug_per_ul": (
                        f"{float(plasmid.get('dna_stock_ug_per_ul') or 1.0):g}"
                    ),
                }
            )
    planned_date = group.get("planned_date") or dt.date.today().isoformat()
    payload = {
        "name": f"{project['name']} · 第{int(group['group_no'])}组",
        "planned_at": planned_date,
        "cell_line": project["cell_line"],
        "operator": project.get("operator") or "",
        "note": project.get("fixed_sop") or project.get("note") or "",
        "project_id": project["project_id"],
        "group_id": group["group_id"],
        "vessel_type": project["vessel_type"],
        "seeded_volume_ml": project["seeded_volume_ml"],
        "csv_text": buffer.getvalue(),
    }
    settings = dict(transfection_plan.PLAN_DEFAULT_SETTINGS)
    settings.update(
        {
            "pei_stock_mg_per_ml": project["pei_stock_mg_per_ml"],
            "complex_volume_mode": project["complex_volume_mode"],
            "dna_diluent_share_percent": 50.0,
            "overage_percent": 0.0,
            "min_pipette_volume_ul": 1.0,
        }
    )
    return transfection_plan.build_plan(payload, settings)


def create_plan_for_group(database, project: dict, group: dict) -> int:
    """生成并落库第 N 组方案；已存在同组方案时直接返回其编号。"""
    existing = database.list_transfection_plans(limit=1, group_id=group["group_id"])
    if existing:
        return int(existing[0]["plan_id"])
    plan = build_plan_from_project(project, group)
    result = database.create_transfection_plan(
        name=plan["name"],
        planned_at=plan["planned_at"],
        cell_line=plan["cell_line"],
        operator=plan["operator"],
        note=plan["note"],
        measured_density=plan["measured_density"],
        measured_at=plan["measured_at"],
        stock_volume_ml=plan["stock_volume_ml"],
        project_id=plan.get("project_id"),
        group_id=plan.get("group_id"),
        vessel_type=plan.get("vessel_type") or "plate",
        seeded_volume_ml=plan.get("seeded_volume_ml"),
        settings=plan["settings"],
        conditions=plan["conditions"],
    )
    return int(result["plan_id"])


def project_edit_form(project_row: dict, groups: list[dict]) -> dict:
    """把已有项目/实验组还原成新建项目表单结构，供编辑页预填。"""
    form = project_form_defaults()
    project_fields = (
        "name",
        "cell_line",
        "operator",
        "note",
        "design_csv",
        "vessel_type",
        "vessel_label",
        "seeded_volume_ml",
        "medium_volume_ml",
        "vessels_per_condition",
        "complex_volume_ml",
        "complex_volume_mode",
        "dna_stock_a_ug_per_ul",
        "dna_stock_b_ug_per_ul",
        "pei_stock_mg_per_ml",
        "plasmid_a_name",
        "plasmid_a_target",
        "plasmid_b_name",
        "plasmid_b_target",
        "dna_mass_ratio_a",
        "dna_mass_ratio_b",
        "feed_ratio",
        "harvest_days",
        "density_tolerance",
        "fixed_sop",
    )
    for field in project_fields:
        value = project_row.get(field)
        form[field] = "" if value is None else str(value)
    plasmids = list(project_row.get("plasmids") or [])
    if not plasmids:
        for prefix in ("a", "b"):
            name = str(project_row.get(f"plasmid_{prefix}_name") or "").strip()
            if not name:
                continue
            plasmids.append(
                {
                    "name": name,
                    "target": project_row.get(f"plasmid_{prefix}_target") or "",
                    "dna_stock_ug_per_ul": project_row.get(
                        f"dna_stock_{prefix}_ug_per_ul"
                    )
                    or 1.0,
                    "mass_ratio": project_row.get(f"dna_mass_ratio_{prefix}") or 1.0,
                }
            )
    form["plasmids"] = plasmids
    for group in groups or []:
        group_no = int(group.get("group_no") or 0)
        if group_no not in (1, 2, 3):
            continue
        form[f"group_{group_no}_date"] = group.get("planned_date") or ""
        form[f"group_{group_no}_prefix"] = group.get("batch_prefix") or ""
        form[f"group_{group_no}_count"] = str(len(group.get("batch_ids") or []))
        form[f"group_{group_no}_passage"] = group.get("cell_passage") or ""
        form[f"group_{group_no}_media_lot"] = group.get("media_lot") or ""
        form[f"group_{group_no}_shaker"] = group.get("shaker") or ""
        form[f"group_{group_no}_status"] = group.get("status") or "PLANNED"
    return form


def edit_project(database, project_id: int, form: dict) -> dict:
    """编辑未执行项目：更新项目/实验组，并重新生成已存在的未执行方案。"""
    project_row = database.get_project(project_id)
    if project_row is None:
        raise ProjectInputError(f"项目不存在：{project_id}")
    if not database.project_is_editable(project_id):
        raise ProjectInputError("项目已有执行/过程数据，不能编辑")
    project_fields, groups = parse_project_form(form)
    existing_groups = {
        int(group["group_no"]): group
        for group in database.list_project_groups(project_id)
    }
    for group in groups:
        group_no = int(group["group_no"])
        if group_no in existing_groups:
            group["group_id"] = existing_groups[group_no]["group_id"]
    existing_plans = database.list_transfection_plans(
        limit=200, project_id=project_id
    )
    plans_by_group = {
        int(plan["group_id"]): plan
        for plan in existing_plans
        if plan.get("group_id") is not None
    }
    for group_id, plan in plans_by_group.items():
        if not any(int(group.get("group_id") or 0) == group_id for group in groups):
            raise ProjectInputError(
                "已有方案的实验组不能删除；请保留该组或先删除其方案"
            )
    project_for_build = {
        **project_row,
        **project_fields,
        "project_id": int(project_id),
    }
    built_plans = []
    for group in groups:
        existing_plan = plans_by_group.get(int(group.get("group_id") or 0))
        if existing_plan is None:
            continue
        built_plans.append(
            (
                int(existing_plan["plan_id"]),
                build_plan_from_project(project_for_build, group),
            )
        )
    database.update_project(
        project_id, fields=project_fields, groups=groups
    )
    for plan_id, new_plan in built_plans:
        database.update_transfection_plan(
            plan_id,
            {
                "name": new_plan["name"],
                "planned_at": new_plan["planned_at"],
                "cell_line": new_plan["cell_line"],
                "operator": new_plan["operator"],
                "note": new_plan["note"],
                "vessel_type": new_plan["vessel_type"],
                "seeded_volume_ml": new_plan["seeded_volume_ml"],
                "settings": new_plan["settings"],
                "conditions": new_plan["conditions"],
            },
        )
    return database.get_project(project_id)

"""转染实验方案的 CSV / XLSX 导出。

CSV 使用英文列名（便于再加工），XLSX 使用中文表头（便于实验记录）。
两者都从已计算的方案快照生成，不访问数据库。
"""
from __future__ import annotations

import csv
import io

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from transfection_plan import ADJUSTMENT_LABELS

CSV_COLUMNS = (
    "plan_id",
    "plan_name",
    "planned_at",
    "cell_line",
    "operator",
    "plan_note",
    "measured_density_x1e6_per_ml",
    "measured_at",
    "stock_volume_ml",
    "condition_id",
    "condition_label",
    "batch_id",
    "condition_cell_line",
    "target_density_x1e6_per_ml",
    "seeded_volume_ml",
    "medium_volume_ml",
    "wells",
    "complex_volume_ml",
    "complex_volume_mode",
    "dna_diluent_share_percent",
    "pei_stock_mg_per_ml",
    "pei_dna_mass_ratio",
    "overage_percent",
    "min_pipette_volume_ul",
    "adjust_density",
    "adjustment",
    "working_density_x1e6_per_ml",
    "cell_stock_volume_ml",
    "cell_medium_to_add_ml",
    "cell_supernatant_removed_ml",
    "cells_per_well",
    "cells_prepared",
    "medium_per_well_ml",
    "medium_prepared_total_ml",
    "host_medium_total_ml",
    "condition_note",
    "plasmid_name",
    "target_gene",
    "dna_ug_per_million_cells",
    "dna_stock_ug_per_ul",
    "dna_ug_per_well",
    "dna_stock_volume_ul_per_well",
    "dna_ug_prepared",
    "dna_stock_volume_ul_prepared",
    "plasmid_note",
    "total_dna_ug_per_million_cells",
    "total_dna_ug_per_well",
    "total_dna_stock_volume_ul_per_well",
    "total_dna_ug_prepared",
    "total_dna_stock_volume_ul_prepared",
    "dna_dilution_factor",
    "dna_diluent_to_stock_ratio",
    "pei_ug_per_well",
    "pei_volume_ul_per_well",
    "pei_ug_prepared",
    "pei_volume_ul_prepared",
    "dna_tube_diluent_ul_prepared",
    "pei_tube_diluent_ul_prepared",
    "final_volume_ul_per_well",
    "final_volume_ul_prepared",
    "provisional",
    "error",
    "warnings",
)

CONDITION_EXPORT_COLUMNS = (
    "condition_id",
    "condition_label",
    "batch_id",
    "cell_line",
    "target_density_x1e6_per_ml",
    "seeded_volume_ml",
    "medium_volume_ml",
    "wells",
    "complex_volume_ml",
    "complex_volume_mode",
    "adjust_density",
    "adjustment",
    "measured_density_x1e6_per_ml",
    "working_density_x1e6_per_ml",
    "cell_stock_volume_ml",
    "cell_medium_to_add_ml",
    "cell_supernatant_removed_ml",
    "cells_per_well",
    "cells_prepared",
    "medium_prepared_total_ml",
    "host_medium_total_ml",
    "total_dna_ug_per_well",
    "total_dna_ug_prepared",
    "total_dna_stock_volume_ul_prepared",
    "pei_ug_per_well",
    "pei_volume_ul_per_well",
    "pei_ug_prepared",
    "pei_volume_ul_prepared",
    "final_volume_ul_per_well",
    "final_volume_ul_prepared",
    "provisional",
    "error",
    "warnings",
)

CN_HEADERS = {
    "plan_id": "方案编号",
    "plan_name": "方案名称",
    "planned_at": "实验日期",
    "cell_line": "细胞系",
    "operator": "操作人",
    "plan_note": "方案备注",
    "measured_density_x1e6_per_ml": "实测细胞密度（×10⁶ cells/mL）",
    "measured_at": "计数时间",
    "stock_volume_ml": "可用细胞悬液（mL）",
    "condition_id": "条件编号",
    "condition_label": "条件名称",
    "batch_id": "实验批号",
    "condition_cell_line": "条件细胞系",
    "target_density_x1e6_per_ml": "目标密度（×10⁶ cells/mL）",
    "seeded_volume_ml": "每孔接种体积（mL）",
    "medium_volume_ml": "每孔培养基体积（mL）",
    "wells": "孔数",
    "complex_volume_ml": "每孔复合物体积（mL）",
    "complex_volume_mode": "复合物体积口径",
    "dna_diluent_share_percent": "DNA 管稀释液比例（%）",
    "pei_stock_mg_per_ml": "PEI 母液浓度（mg/mL）",
    "pei_dna_mass_ratio": "PEI:DNA 质量比",
    "overage_percent": "损耗余量（%）",
    "min_pipette_volume_ul": "移液下限（µL）",
    "adjust_density": "是否调整密度",
    "adjustment": "密度调整",
    "working_density_x1e6_per_ml": "工作密度（×10⁶ cells/mL）",
    "cell_stock_volume_ml": "细胞悬液取用量（mL）",
    "cell_medium_to_add_ml": "细胞悬液补液/重悬（mL）",
    "cell_supernatant_removed_ml": "去上清体积（mL）",
    "cells_per_well": "每孔实际细胞数",
    "cells_prepared": "建议准备细胞数",
    "medium_per_well_ml": "每孔培养基体积（mL）",
    "medium_prepared_total_ml": "培养基总量（含余量，mL）",
    "host_medium_total_ml": "宿主培养基合计（mL）",
    "condition_note": "条件备注",
    "plasmid_name": "质粒名称",
    "target_gene": "目的基因",
    "dna_ug_per_million_cells": "每 10⁶ 细胞 DNA（µg）",
    "dna_stock_ug_per_ul": "DNA 母液（µg/µL）",
    "dna_ug_per_well": "实际 DNA（µg/孔）",
    "dna_stock_volume_ul_per_well": "DNA 母液体积（µL/孔）",
    "dna_ug_prepared": "实际 DNA（µg，含余量）",
    "dna_stock_volume_ul_prepared": "DNA 母液体积（µL，含余量）",
    "plasmid_note": "质粒备注",
    "total_dna_ug_per_million_cells": "总 DNA（µg/10⁶ cells）",
    "total_dna_ug_per_well": "总 DNA（µg/孔）",
    "total_dna_stock_volume_ul_per_well": "总 DNA 母液体积（µL/孔）",
    "total_dna_ug_prepared": "总 DNA（µg，含余量）",
    "total_dna_stock_volume_ul_prepared": "总 DNA 母液体积（µL，含余量）",
    "dna_dilution_factor": "质粒稀释倍数（总/母液）",
    "dna_diluent_to_stock_ratio": "质粒稀释剂/母液比例",
    "pei_ug_per_well": "PEI（µg/孔）",
    "pei_volume_ul_per_well": "PEI 体积（µL/孔）",
    "pei_ug_prepared": "PEI（µg，含余量）",
    "pei_volume_ul_prepared": "PEI 体积（µL，含余量）",
    "dna_tube_diluent_ul_prepared": "DNA 管稀释液（µL，含余量）",
    "pei_tube_diluent_ul_prepared": "PEI 管稀释液（µL，含余量）",
    "final_volume_ul_per_well": "最终体积（µL/孔）",
    "final_volume_ul_prepared": "最终体积（µL，含余量）",
    "provisional": "按目标密度暂算",
    "error": "错误",
    "warnings": "注意",
}


def _bool_text(value) -> str:
    return "是" if value else "否"


def _warnings_text(value) -> str:
    if not value:
        return ""
    if isinstance(value, (list, tuple)):
        return "；".join(str(item) for item in value)
    return str(value)


def flatten_rows(plan: dict) -> list[dict]:
    """每行一个「条件-质粒」，元数据与条件合计重复，便于 CSV/XLSX 筛选。"""
    rows = []
    for condition in plan.get("conditions") or []:
        calc = condition.get("calculation") or {}
        recipe = calc.get("recipe") or {}
        per = recipe.get("per_vessel") or {}
        base = {
            "plan_id": plan.get("plan_id"),
            "plan_name": plan.get("name"),
            "planned_at": plan.get("planned_at"),
            "cell_line": plan.get("cell_line"),
            "operator": plan.get("operator"),
            "plan_note": plan.get("note"),
            "measured_density_x1e6_per_ml": plan.get("measured_density"),
            "measured_at": plan.get("measured_at"),
            "stock_volume_ml": plan.get("stock_volume_ml"),
            "condition_id": condition.get("condition_id"),
            "condition_label": condition.get("label"),
            "batch_id": condition.get("batch_id"),
            "condition_cell_line": condition.get("cell_line"),
            "target_density_x1e6_per_ml": condition.get("target_density"),
            "seeded_volume_ml": condition.get("seeded_volume_ml"),
            "medium_volume_ml": condition.get("medium_volume_ml"),
            "wells": condition.get("wells"),
            "complex_volume_ml": condition.get("complex_volume_ml"),
            "complex_volume_mode": condition.get("complex_volume_mode"),
            "dna_diluent_share_percent": condition.get("dna_diluent_share_percent"),
            "pei_stock_mg_per_ml": condition.get("pei_stock_mg_per_ml"),
            "pei_dna_mass_ratio": condition.get("pei_dna_mass_ratio"),
            "overage_percent": condition.get("overage_percent"),
            "min_pipette_volume_ul": condition.get("min_pipette_volume_ul"),
            "adjust_density": _bool_text(condition.get("adjust_density")),
            "adjustment": calc.get("adjustment"),
            "working_density_x1e6_per_ml": calc.get("working_density"),
            "cell_stock_volume_ml": calc.get("cell_stock_volume_ml"),
            "cell_medium_to_add_ml": calc.get("medium_to_add_ml"),
            "cell_supernatant_removed_ml": calc.get("supernatant_removed_ml"),
            "cells_per_well": calc.get("cells_per_well"),
            "cells_prepared": calc.get("cells_prepared"),
            "medium_per_well_ml": calc.get("medium_per_well_ml"),
            "medium_prepared_total_ml": calc.get("medium_prepared_total_ml"),
            "host_medium_total_ml": calc.get("host_medium_total_ml"),
            "condition_note": condition.get("note"),
            "total_dna_ug_per_million_cells": per.get("dna_ug_per_million_cells"),
            "total_dna_ug_per_well": calc.get("dna_ug_per_well_total"),
            "total_dna_stock_volume_ul_per_well": calc.get(
                "dna_stock_volume_ul_per_well_total"
            ),
            "total_dna_ug_prepared": calc.get("dna_ug_prepared_total"),
            "total_dna_stock_volume_ul_prepared": calc.get(
                "dna_stock_volume_ul_prepared_total"
            ),
            "dna_dilution_factor": calc.get("dna_dilution_factor"),
            "dna_diluent_to_stock_ratio": calc.get("dna_diluent_to_stock_ratio"),
            "pei_ug_per_well": calc.get("pei_ug_per_well"),
            "pei_volume_ul_per_well": calc.get("pei_volume_ul_per_well"),
            "pei_ug_prepared": calc.get("pei_ug_prepared"),
            "pei_volume_ul_prepared": calc.get("pei_volume_ul_prepared"),
            "dna_tube_diluent_ul_prepared": calc.get(
                "dna_tube_diluent_ul_prepared"
            ),
            "pei_tube_diluent_ul_prepared": calc.get(
                "pei_tube_diluent_ul_prepared"
            ),
            "final_volume_ul_per_well": calc.get("final_volume_ul_per_well"),
            "final_volume_ul_prepared": calc.get("final_volume_ul_prepared"),
            "provisional": _bool_text(calc.get("provisional")),
            "error": calc.get("error") or "",
            "warnings": _warnings_text(calc.get("warnings")),
        }
        plasmids = calc.get("plasmids") or []
        if not plasmids:
            rows.append(dict(base))
            continue
        for plasmid in plasmids:
            row = dict(base)
            row.update(
                {
                    "plasmid_name": plasmid.get("name"),
                    "target_gene": plasmid.get("target_gene"),
                    "dna_ug_per_million_cells": plasmid.get(
                        "dna_ug_per_million_cells"
                    ),
                    "dna_stock_ug_per_ul": plasmid.get("dna_stock_ug_per_ul"),
                    "dna_ug_per_well": plasmid.get("dna_ug_per_well"),
                    "dna_stock_volume_ul_per_well": plasmid.get(
                        "dna_stock_volume_ul_per_well"
                    ),
                    "dna_ug_prepared": plasmid.get("dna_ug_prepared"),
                    "dna_stock_volume_ul_prepared": plasmid.get(
                        "dna_stock_volume_ul_prepared"
                    ),
                    "plasmid_note": plasmid.get("note"),
                }
            )
            rows.append(row)
    return rows


def condition_rows(plan: dict) -> list[dict]:
    """每个条件一行的汇总。"""
    rows = []
    for condition in plan.get("conditions") or []:
        calc = condition.get("calculation") or {}
        rows.append(
            {
                "condition_id": condition.get("condition_id"),
                "condition_label": condition.get("label"),
                "batch_id": condition.get("batch_id"),
                "cell_line": condition.get("cell_line"),
                "target_density_x1e6_per_ml": condition.get("target_density"),
                "seeded_volume_ml": condition.get("seeded_volume_ml"),
                "medium_volume_ml": condition.get("medium_volume_ml"),
                "wells": condition.get("wells"),
                "complex_volume_ml": condition.get("complex_volume_ml"),
                "complex_volume_mode": condition.get("complex_volume_mode"),
                "adjust_density": _bool_text(condition.get("adjust_density")),
                "adjustment": calc.get("adjustment"),
                "measured_density_x1e6_per_ml": plan.get("measured_density"),
                "working_density_x1e6_per_ml": calc.get("working_density"),
                "cell_stock_volume_ml": calc.get("cell_stock_volume_ml"),
                "cell_medium_to_add_ml": calc.get("medium_to_add_ml"),
                "cell_supernatant_removed_ml": calc.get("supernatant_removed_ml"),
                "cells_per_well": calc.get("cells_per_well"),
                "cells_prepared": calc.get("cells_prepared"),
                "medium_prepared_total_ml": calc.get("medium_prepared_total_ml"),
                "host_medium_total_ml": calc.get("host_medium_total_ml"),
                "total_dna_ug_per_well": calc.get("dna_ug_per_well_total"),
                "total_dna_ug_prepared": calc.get("dna_ug_prepared_total"),
                "total_dna_stock_volume_ul_prepared": calc.get(
                    "dna_stock_volume_ul_prepared_total"
                ),
                "pei_ug_per_well": calc.get("pei_ug_per_well"),
                "pei_volume_ul_per_well": calc.get("pei_volume_ul_per_well"),
                "pei_ug_prepared": calc.get("pei_ug_prepared"),
                "pei_volume_ul_prepared": calc.get("pei_volume_ul_prepared"),
                "final_volume_ul_per_well": calc.get("final_volume_ul_per_well"),
                "final_volume_ul_prepared": calc.get("final_volume_ul_prepared"),
                "provisional": _bool_text(calc.get("provisional")),
                "error": calc.get("error") or "",
                "warnings": _warnings_text(calc.get("warnings")),
            }
        )
    return rows


def process_rows(plan: dict) -> list[dict]:
    label_by_id = {
        condition.get("condition_id"): condition.get("label")
        for condition in plan.get("conditions") or []
    }
    return [
        {
            "condition_id": row.get("condition_id"),
            "condition_label": label_by_id.get(row.get("condition_id")),
            "batch_id": row.get("batch_id"),
            "d1_density": row.get("d1_density"),
            "d1_viability": row.get("d1_viability"),
            "d1_diameter": row.get("d1_diameter"),
            "d35_density": row.get("d35_density"),
            "d35_viability": row.get("d35_viability"),
            "d35_diameter": row.get("d35_diameter"),
            "harvest_density": row.get("harvest_density"),
            "harvest_viability": row.get("harvest_viability"),
            "harvest_diameter": row.get("harvest_diameter"),
            "titer_mg_per_l": row.get("titer_mg_per_l"),
            "purity_percent": row.get("purity_percent"),
            "feed_volume_ml": row.get("feed_volume_ml"),
            "note": row.get("note"),
        }
        for row in (plan.get("process") or [])
    ]


def csv_bytes(plan: dict) -> bytes:
    rows = flatten_rows(plan)
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=list(CSV_COLUMNS), lineterminator="\n")
    writer.writeheader()
    for row in rows:
        writer.writerow({key: row.get(key, "") for key in CSV_COLUMNS})
    return buffer.getvalue().encode("utf-8-sig")


def _write_sheet(ws, headers: list[tuple[str, str]], rows: list[dict]) -> None:
    bold = Font(bold=True)
    fill = PatternFill("solid", fgColor="E8EEF7")
    wrap = Alignment(vertical="top", wrap_text=True)
    for col_index, (_, header) in enumerate(headers, start=1):
        cell = ws.cell(row=1, column=col_index, value=header)
        cell.font = bold
        cell.fill = fill
        cell.alignment = wrap
    for row_index, row in enumerate(rows, start=2):
        for col_index, (key, _) in enumerate(headers, start=1):
            value = row.get(key)
            if key == "adjustment":
                value = ADJUSTMENT_LABELS.get(str(value), value)
            cell = ws.cell(row=row_index, column=col_index, value=value)
            cell.alignment = wrap
    ws.freeze_panes = "A2"
    for col_index, (key, header) in enumerate(headers, start=1):
        max_len = len(str(header))
        for row in rows[:200]:
            value = row.get(key)
            if key == "adjustment":
                value = ADJUSTMENT_LABELS.get(str(value), value)
            if value is not None:
                max_len = max(max_len, len(str(value)))
        ws.column_dimensions[get_column_letter(col_index)].width = min(
            max(max_len * 1.2, 10), 40
        )


def xlsx_bytes(plan: dict) -> bytes:
    workbook = Workbook()
    info = workbook.active
    info.title = "实验信息"
    settings = plan.get("settings") or {}
    project = plan.get("project") or {}
    group = plan.get("group") or {}
    unit = "管" if str(plan.get("vessel_type") or "plate") == "tube" else "孔"
    info_rows = [
        ("方案编号", plan.get("plan_id")),
        ("方案名称", plan.get("name")),
        ("实验日期", plan.get("planned_at")),
        ("细胞系", plan.get("cell_line")),
        ("项目", project.get("name")),
        ("实验组", f"第{group.get('group_no')}组" if group.get("group_no") else None),
        ("操作人", plan.get("operator")),
        ("方案备注", plan.get("note")),
        ("容器", project.get("vessel_label") or ("生物反应管" if unit == "管" else "孔板")),
        (f"每{unit}细胞悬液（mL）", plan.get("seeded_volume_ml")),
        ("实测细胞密度（×10⁶ cells/mL）", plan.get("measured_density")),
        ("计数时间", plan.get("measured_at")),
        ("可用细胞悬液（mL）", plan.get("stock_volume_ml")),
        ("PEI 母液浓度（mg/mL）", settings.get("pei_stock_mg_per_ml")),
        ("PEI:DNA 质量比", settings.get("pei_dna_mass_ratio")),
        ("复合物体积口径", settings.get("complex_volume_mode")),
        ("DNA 管稀释液比例（%）", settings.get("dna_diluent_share_percent")),
        ("损耗余量（%）", settings.get("overage_percent")),
        ("移液下限（µL）", settings.get("min_pipette_volume_ul")),
        ("方案状态", plan.get("status")),
        ("转染记录号", plan.get("run_id")),
    ]
    info.append(["项目", "值"])
    for key, value in info_rows:
        info.append([key, value])
    info["A1"].font = Font(bold=True)
    info["B1"].font = Font(bold=True)
    info.column_dimensions["A"].width = 30
    info.column_dimensions["B"].width = 40
    for row in info.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = Alignment(vertical="top", wrap_text=True)

    summary_sheet = workbook.create_sheet("条件汇总")
    def headers_for(columns):
        result = []
        for key in columns:
            label = CN_HEADERS.get(key, key)
            if unit == "管":
                label = label.replace("孔", "管").replace("接种体积", "细胞悬液体积")
            result.append((key, label))
        return result

    _write_sheet(
        summary_sheet,
        headers_for(CONDITION_EXPORT_COLUMNS),
        condition_rows(plan),
    )

    detail_sheet = workbook.create_sheet("质粒明细")
    _write_sheet(
        detail_sheet,
        headers_for(CSV_COLUMNS),
        flatten_rows(plan),
    )

    process_data = process_rows(plan)
    if process_data:
        process_sheet = workbook.create_sheet("过程追踪")
        _write_sheet(
            process_sheet,
            [
                ("condition_id", "条件编号"),
                ("condition_label", "条件名称"),
                ("batch_id", "实验批号"),
                ("d1_density", "D1 密度"),
                ("d1_viability", "D1 活率"),
                ("d1_diameter", "D1 直径"),
                ("d35_density", "D3-5 密度"),
                ("d35_viability", "D3-5 活率"),
                ("d35_diameter", "D3-5 直径"),
                ("harvest_density", "收获密度"),
                ("harvest_viability", "收获活率"),
                ("harvest_diameter", "收获直径"),
                ("titer_mg_per_l", "表达量 mg/L"),
                ("purity_percent", "纯度 %"),
                ("feed_volume_ml", "补料 mL"),
                ("note", "备注"),
            ],
            process_data,
        )

    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()

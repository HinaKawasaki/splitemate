"""转染实验方案：批量条件、细胞密度调整与按 10⁶ 细胞计算 DNA。

方案与「转染记录」分开：
  * 方案是转染前的实验设计，可反复修改计数结果、稀释/浓缩与条件；
  * 执行后再由方案生成/保存为转染记录。

数据形状
--------
方案：{name, planned_at, cell_line, operator, note, measured_density,
      measured_at, stock_volume_ml, settings, conditions}
条件：{condition_id, label, cell_line, target_density, seeded_volume_ml,
      medium_volume_ml, wells, complex_volume_ml, ... , plasmids}
质粒：{name, target_gene, dna_ug_per_million_cells, dna_stock_ug_per_ul}

单位
----
* target_density / measured_density：×10⁶ cells/mL（与传代 C2 一致）；
* 体积：mL；DNA 质量：µg；DNA 母液：µg/µL；PEI 母液：mg/mL；
* DNA 实际用量按每 10⁶ 细胞剂量计算：
      DNA (µg/孔) = 工作密度(×10⁶ cells/mL) × 接种体积(mL) × 剂量(µg/10⁶ cells)

批量导入使用长表 CSV：一行一个「条件-质粒」组合，同条件多行表示共转染。
导入时把条件级字段解析为生效值；后续修改方案级默认值不会改动已导入的条件。
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import math

import transfection

PLAN_SETTING_FIELDS = (
    "pei_stock_mg_per_ml",
    "pei_dna_mass_ratio",
    "complex_volume_mode",
    "dna_diluent_share_percent",
    "overage_percent",
    "min_pipette_volume_ul",
)

PLAN_DEFAULT_SETTINGS = {
    "pei_stock_mg_per_ml": 1.0,
    "pei_dna_mass_ratio": 2.0,
    "complex_volume_mode": "final",
    "dna_diluent_share_percent": 50.0,
    "overage_percent": 0.0,
    "min_pipette_volume_ul": 1.0,
}

CSV_REQUIRED_COLUMNS = (
    "condition_id",
    "target_density_x1e6_per_ml",
    "seeded_volume_ml",
    "medium_volume_ml",
    "wells",
    "complex_volume_ml",
    "plasmid_name",
    "dna_ug_per_million_cells",
    "dna_stock_ug_per_ul",
)

CSV_OPTIONAL_COLUMNS = (
    "condition_label",
    "batch_id",
    "cell_line",
    "complex_volume_mode",
    "dna_diluent_share_percent",
    "pei_stock_mg_per_ml",
    "pei_dna_mass_ratio",
    "overage_percent",
    "min_pipette_volume_ul",
    "adjust_density",
    "condition_note",
    "target_gene",
    "plasmid_note",
)

CSV_COLUMNS = CSV_REQUIRED_COLUMNS + CSV_OPTIONAL_COLUMNS

HEADER_ALIASES = {
    "target_density": "target_density_x1e6_per_ml",
    "target_density_x1e6_per_ml": "target_density_x1e6_per_ml",
    # 常见中文表头
    "条件编号": "condition_id",
    "条件ID": "condition_id",
    "条件名称": "condition_label",
    "实验批号": "batch_id",
    "批次号": "batch_id",
    "细胞系": "cell_line",
    "细胞系名称": "cell_line",
    "目标密度": "target_density_x1e6_per_ml",
    "接种体积": "seeded_volume_ml",
    "细胞悬液体积": "seeded_volume_ml",
    "培养基体积": "medium_volume_ml",
    "宿主细胞培养液用量": "medium_volume_ml",
    "孔数": "wells",
    "复孔数": "wells",
    "复合物体积": "complex_volume_ml",
    "质粒名称": "plasmid_name",
    "质粒": "plasmid_name",
    "目的基因": "target_gene",
    "目的基因名称": "target_gene",
    "每10^6细胞DNA用量": "dna_ug_per_million_cells",
    "每百万细胞DNA用量": "dna_ug_per_million_cells",
    "DNA母液浓度": "dna_stock_ug_per_ul",
    "质粒母液浓度": "dna_stock_ug_per_ul",
    "条件备注": "condition_note",
    "质粒备注": "plasmid_note",
    "是否调整密度": "adjust_density",
    "复合物体积口径": "complex_volume_mode",
    "DNA管稀释液比例": "dna_diluent_share_percent",
    "PEI母液浓度": "pei_stock_mg_per_ml",
    "PEI:DNA质量比": "pei_dna_mass_ratio",
    "损耗余量": "overage_percent",
    "移液下限": "min_pipette_volume_ul",
}

MAX_CONDITIONS = 200
MAX_PLASMIDS_PER_CONDITION = 50
MAX_ROWS = 5000

ADJUSTMENT_LABELS = {
    "dilute": "稀释",
    "concentrate": "浓缩",
    "none": "无需调整",
    "no_adjust": "不调整（用实测密度）",
    "count_missing": "待计数（按目标暂算）",
}

CONDITION_NUMBER_FIELDS = {
    "target_density_x1e6_per_ml": ("目标密度", 0.0, None, True),
    "seeded_volume_ml": ("接种体积", 0.0, None, True),
    "medium_volume_ml": ("培养基体积", 0.0, None, False),
    "complex_volume_ml": ("复合物体积", 0.0, None, True),
    "dna_diluent_share_percent": ("DNA 管稀释液比例", 0.0, 100.0, False),
    "pei_stock_mg_per_ml": ("PEI 母液浓度", 0.0, None, True),
    "pei_dna_mass_ratio": ("PEI:DNA 质量比", 0.0, None, True),
    "overage_percent": ("损耗余量", 0.0, 100.0, False),
    "min_pipette_volume_ul": ("移液下限", 0.0, 1000.0, True),
}

CONDITION_TEXT_FIELDS = {
    "condition_label": ("条件名称", 80),
    "batch_id": ("实验批号", 80),
    "cell_line": ("细胞系", 80),
    "condition_note": ("条件备注", 500),
}


class PlanInputError(ValueError):
    """方案输入不合法；接口层会转成 400。"""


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
        raise PlanInputError(f"缺少{label}")
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise PlanInputError(f"{label}必须是数字：{value!r}") from None
    if not math.isfinite(number):
        raise PlanInputError(f"{label}必须是有限数字：{value!r}")
    if minimum is not None:
        if exclusive_min and number <= minimum:
            raise PlanInputError(f"{label}必须大于 {minimum:g}")
        if not exclusive_min and number < minimum:
            raise PlanInputError(f"{label}不能小于 {minimum:g}")
    if maximum is not None and number > maximum:
        raise PlanInputError(f"{label}不能大于 {maximum:g}")
    return number


def _text(value, label: str, max_len: int, *, optional: bool = True) -> str:
    text = str(value or "").strip()
    if not text and not optional:
        raise PlanInputError(f"缺少{label}")
    if len(text) > max_len:
        raise PlanInputError(f"{label}不能超过 {max_len} 个字符")
    return text


def _parse_bool(value, default: bool = True) -> bool:
    if value is None or (isinstance(value, str) and not value.strip()):
        return default
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in ("1", "true", "yes", "y", "是", "要", "调整"):
        return True
    if text in ("0", "false", "no", "n", "否", "不", "不调整"):
        return False
    raise PlanInputError(f"布尔值无法识别：{value!r}（可用 true/false、是/否、1/0）")


def _parse_date(value, label: str, default=None) -> str:
    if value in (None, "") and default is not None:
        return default.isoformat() if isinstance(default, dt.date) else str(default)
    if value in (None, ""):
        return dt.date.today().isoformat()
    try:
        return dt.date.fromisoformat(str(value).strip()).isoformat()
    except ValueError:
        raise PlanInputError(f"{label}格式应为 YYYY-MM-DD：{value}") from None


def _parse_datetime_or_date(value, label: str) -> str | None:
    if value in (None, ""):
        return None
    text = str(value).strip()
    try:
        parsed = dt.datetime.fromisoformat(text)
    except ValueError:
        raise PlanInputError(
            f"{label}格式应为 ISO 日期或时间（如 2026-12-30 或 2026-12-30T10:00:00）"
        ) from None
    return parsed.isoformat(timespec="seconds")


def normalize_settings(payload: dict | None, base: dict | None = None) -> dict:
    """合并方案级默认值并校验。payload 里的 settings 或同名字段优先。"""
    payload = payload or {}
    source = {**PLAN_DEFAULT_SETTINGS, **(base or {})}
    nested = payload.get("settings")
    if isinstance(nested, dict):
        source.update(nested)
    for field in PLAN_SETTING_FIELDS:
        if field in payload and payload[field] not in (None, ""):
            source[field] = payload[field]

        mode = str(source.get("complex_volume_mode") or "final").strip().lower()
        if mode not in transfection.COMPLEX_VOLUME_MODES:
            raise PlanInputError(
                "复合物体积口径只能是 final（最终总体积）、"
                "per_tube（每管稀释液）或 per_tube_final（每管最终体积）"
            )
    return {
        "pei_stock_mg_per_ml": _number(
            source.get("pei_stock_mg_per_ml"),
            "PEI 母液浓度 pei_stock_mg_per_ml",
            minimum=0,
            exclusive_min=True,
        ),
        "pei_dna_mass_ratio": _number(
            source.get("pei_dna_mass_ratio"),
            "PEI:DNA 质量比 pei_dna_mass_ratio",
            minimum=0,
            exclusive_min=True,
        ),
        "complex_volume_mode": mode,
        "dna_diluent_share_percent": _number(
            source.get("dna_diluent_share_percent"),
            "DNA 管稀释液比例",
            minimum=0,
            maximum=100,
        ),
        "overage_percent": _number(
            source.get("overage_percent"),
            "损耗余量",
            minimum=0,
            maximum=100,
        ),
        "min_pipette_volume_ul": _number(
            source.get("min_pipette_volume_ul"),
            "移液下限",
            minimum=0,
            maximum=1000,
            exclusive_min=True,
        ),
    }


def _normalize_headers(fieldnames) -> list[str]:
    headers = []
    for name in fieldnames or []:
        text = str(name or "").strip().lstrip("\ufeff")
        headers.append(HEADER_ALIASES.get(text, text))
    return headers


def _detect_delimiter(text: str) -> str:
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
        return dialect.delimiter
    except csv.Error:
        return ","


def _parse_condition_cell(row: dict, row_number: int, condition_id: str) -> dict:
    parsed: dict = {}
    for field, (label, minimum, maximum, exclusive) in CONDITION_NUMBER_FIELDS.items():
        raw = row.get(field)
        if raw in (None, "") or (isinstance(raw, str) and not raw.strip()):
            continue
        try:
            parsed[field] = _number(
                raw,
                label,
                minimum=minimum,
                maximum=maximum,
                exclusive_min=exclusive,
            )
        except PlanInputError as exc:
            raise PlanInputError(f"第 {row_number} 行（条件 {condition_id}）：{exc}") from None

    raw_wells = row.get("wells")
    if raw_wells not in (None, "") and not (
        isinstance(raw_wells, str) and not raw_wells.strip()
    ):
        try:
            wells_number = _number(
                raw_wells, "孔数 wells", minimum=0, exclusive_min=True
            )
        except PlanInputError as exc:
            raise PlanInputError(f"第 {row_number} 行（条件 {condition_id}）：{exc}") from None
        if not float(wells_number).is_integer():
            raise PlanInputError(f"第 {row_number} 行（条件 {condition_id}）：孔数必须是整数")
        parsed["wells"] = int(wells_number)

    for field, (label, max_len) in CONDITION_TEXT_FIELDS.items():
        raw = row.get(field)
        if raw in (None, "") or (isinstance(raw, str) and not raw.strip()):
            continue
        parsed[field] = _text(raw, label, max_len)

    raw_mode = row.get("complex_volume_mode")
    if raw_mode not in (None, "") and str(raw_mode).strip():
        mode = str(raw_mode).strip().lower()
        if mode not in transfection.COMPLEX_VOLUME_MODES:
            raise PlanInputError(
                "第 "
                f"{row_number} 行（条件 {condition_id}）：复合物体积口径"
                "只能是 final、per_tube 或 per_tube_final"
            )
        parsed["complex_volume_mode"] = mode

    raw_adjust = row.get("adjust_density")
    if raw_adjust not in (None, "") and str(raw_adjust).strip():
        parsed["adjust_density"] = _parse_bool(raw_adjust)
    return parsed


def _parse_plasmid_row(row: dict, row_number: int, condition_id: str) -> dict:
    name = _text(row.get("plasmid_name"), "质粒名称 plasmid_name", 80, optional=False)
    target_gene = _text(row.get("target_gene"), "目的基因 target_gene", 120)
    note = _text(row.get("plasmid_note"), "质粒备注 plasmid_note", 300)
    try:
        dose = _number(
            row.get("dna_ug_per_million_cells"),
            "每 10⁶ 细胞 DNA 用量 dna_ug_per_million_cells",
            minimum=0,
            exclusive_min=True,
        )
        stock = _number(
            row.get("dna_stock_ug_per_ul"),
            "DNA 母液浓度 dna_stock_ug_per_ul",
            minimum=0,
            exclusive_min=True,
        )
    except PlanInputError as exc:
        raise PlanInputError(f"第 {row_number} 行（条件 {condition_id}）：{exc}") from None
    return {
        "name": name,
        "target_gene": target_gene,
        "dna_ug_per_million_cells": dose,
        "dna_stock_ug_per_ul": stock,
        "note": note,
    }


def parse_conditions_csv(
    csv_text: str, settings: dict, cell_line_default: str = ""
) -> list[dict]:
    """解析长表 CSV：一行一个条件-质粒组合；同条件多行表示共转染。"""
    text = str(csv_text or "").lstrip("\ufeff")
    if not text.strip():
        raise PlanInputError("CSV 内容为空")
    delimiter = _detect_delimiter(text)
    reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
    if not reader.fieldnames:
        raise PlanInputError("CSV 缺少表头")
    reader.fieldnames = _normalize_headers(reader.fieldnames)
    missing = [name for name in CSV_REQUIRED_COLUMNS if name not in reader.fieldnames]
    if missing:
        raise PlanInputError(
            "CSV 缺少必需列：" + "、".join(missing) + "；请下载导入模板对照表头"
        )

    conditions: dict[str, dict] = {}
    order: list[str] = []
    plasmid_names: dict[str, set] = {}
    row_count = 0
    for row_number, raw_row in enumerate(reader, start=2):
        row = {str(key).strip(): value for key, value in raw_row.items() if key is not None}
        if not any(
            value not in (None, "") and str(value).strip() for value in row.values()
        ):
            continue
        row_count += 1
        if row_count > MAX_ROWS:
            raise PlanInputError(f"CSV 行数超过上限 {MAX_ROWS}")
        condition_id = _text(
            row.get("condition_id"), f"第 {row_number} 行条件编号 condition_id", 80,
            optional=False,
        )
        if condition_id not in conditions:
            order.append(condition_id)
            conditions[condition_id] = {"raw": {}, "plasmids": []}
            plasmid_names[condition_id] = set()
        entry = conditions[condition_id]
        parsed_cell = _parse_condition_cell(row, row_number, condition_id)
        for field, value in parsed_cell.items():
            if field in entry["raw"] and entry["raw"][field] != value:
                raise PlanInputError(
                    f"条件 {condition_id} 的字段 {field} 在多行中不一致："
                    f"{entry['raw'][field]!r} vs {value!r}"
                )
            entry["raw"][field] = value
        plasmid = _parse_plasmid_row(row, row_number, condition_id)
        if plasmid["name"] in plasmid_names[condition_id]:
            raise PlanInputError(
                f"条件 {condition_id} 中质粒名称重复：{plasmid['name']}"
            )
        plasmid_names[condition_id].add(plasmid["name"])
        entry["plasmids"].append(plasmid)

    if not order:
        raise PlanInputError("CSV 没有可导入的数据行")
    if len(order) > MAX_CONDITIONS:
        raise PlanInputError(f"条件数量超过上限 {MAX_CONDITIONS}")

    result = []
    for condition_id in order:
        entry = conditions[condition_id]
        raw = entry["raw"]
        for field in (
            "target_density_x1e6_per_ml",
            "seeded_volume_ml",
            "medium_volume_ml",
            "complex_volume_ml",
        ):
            if field not in raw:
                raise PlanInputError(
                    f"条件 {condition_id} 缺少 {field}（请在至少一行填写）"
                )
        if "wells" not in raw:
            raise PlanInputError(f"条件 {condition_id} 缺少 wells（请在至少一行填写）")
        if len(entry["plasmids"]) > MAX_PLASMIDS_PER_CONDITION:
            raise PlanInputError(
                f"条件 {condition_id} 的质粒超过 {MAX_PLASMIDS_PER_CONDITION} 个"
            )
        mode = raw.get("complex_volume_mode", settings["complex_volume_mode"])
        if mode not in transfection.COMPLEX_VOLUME_MODES:
            raise PlanInputError(
                "条件 "
                f"{condition_id}：复合物体积口径只能是 final、per_tube 或 per_tube_final"
            )
        condition = {
            "condition_id": condition_id,
            "label": raw.get("condition_label") or condition_id,
            "batch_id": raw.get("batch_id", ""),
            "cell_line": raw.get("cell_line") or cell_line_default,
            "target_density": raw["target_density_x1e6_per_ml"],
            "seeded_volume_ml": raw["seeded_volume_ml"],
            "medium_volume_ml": raw["medium_volume_ml"],
            "wells": int(raw["wells"]),
            "complex_volume_ml": raw["complex_volume_ml"],
            "complex_volume_mode": mode,
            "dna_diluent_share_percent": raw.get(
                "dna_diluent_share_percent", settings["dna_diluent_share_percent"]
            ),
            "pei_stock_mg_per_ml": raw.get(
                "pei_stock_mg_per_ml", settings["pei_stock_mg_per_ml"]
            ),
            "pei_dna_mass_ratio": raw.get(
                "pei_dna_mass_ratio", settings["pei_dna_mass_ratio"]
            ),
            "overage_percent": raw.get(
                "overage_percent", settings["overage_percent"]
            ),
            "min_pipette_volume_ul": raw.get(
                "min_pipette_volume_ul", settings["min_pipette_volume_ul"]
            ),
            "adjust_density": raw.get("adjust_density", True),
            "note": raw.get("condition_note", ""),
            "plasmids": entry["plasmids"],
        }
        result.append(condition)
    return result


def build_plan(payload: dict | None, defaults: dict | None = None) -> dict:
    """把导入表单/接口请求变成可落库的方案文档。"""
    if payload is None:
        payload = {}
    if not isinstance(payload, dict):
        raise PlanInputError("请求体必须是 JSON 对象")
    planned_at = _parse_date(
        payload.get("planned_at") or payload.get("date"), "实验日期", default=dt.date.today()
    )
    cell_line = _text(
        payload.get("cell_line"), "细胞系 cell_line", 80, optional=False
    )
    name = _text(payload.get("name"), "方案名称 name", 120, optional=True)
    if not name:
        name = f"转染方案 {planned_at}"
    measured_density = _number(
        payload.get("measured_density"),
        "实测细胞密度 measured_density（×10⁶ cells/mL）",
        minimum=0,
        exclusive_min=True,
        optional=True,
    )
    stock_volume_ml = _number(
        payload.get("stock_volume_ml"),
        "可用细胞悬液体积 stock_volume_ml",
        minimum=0,
        exclusive_min=True,
        optional=True,
    )
    project_id = _number(
        payload.get("project_id"),
        "项目编号 project_id",
        minimum=1,
        optional=True,
    )
    group_id = _number(
        payload.get("group_id"),
        "项目分组编号 group_id",
        minimum=1,
        optional=True,
    )
    vessel_type = str(payload.get("vessel_type") or "plate").strip().lower()
    if vessel_type not in ("plate", "tube"):
        raise PlanInputError("容器类型 vessel_type 只能是 plate 或 tube")
    seeded_volume_ml = _number(
        payload.get("seeded_volume_ml"),
        "每管/每孔细胞悬液体积 seeded_volume_ml",
        minimum=0,
        exclusive_min=True,
        optional=True,
    )
    settings = normalize_settings(payload, defaults)
    csv_text = payload.get("csv_text")
    if not csv_text or not str(csv_text).strip():
        raise PlanInputError("缺少 CSV 内容（上传文件或粘贴长表 CSV）")
    conditions = parse_conditions_csv(str(csv_text), settings, cell_line)
    return {
        "name": name,
        "planned_at": planned_at,
        "cell_line": cell_line,
        "operator": _text(payload.get("operator"), "操作人 operator", 80),
        "note": _text(payload.get("note"), "备注 note", 1000),
        "measured_density": measured_density,
        "measured_at": _parse_datetime_or_date(
            payload.get("measured_at"), "计数时间 measured_at"
        ),
        "stock_volume_ml": stock_volume_ml,
        "project_id": int(project_id) if project_id is not None else None,
        "group_id": int(group_id) if group_id is not None else None,
        "vessel_type": vessel_type,
        "seeded_volume_ml": seeded_volume_ml,
        "settings": settings,
        "conditions": conditions,
    }


def normalize_plan_update(payload: dict | None) -> dict:
    """计数更新表单/接口：只返回出现过的字段。空字符串表示清空可空字段。"""
    payload = payload or {}
    fields: dict = {}
    if "measured_density" in payload:
        fields["measured_density"] = _number(
            payload.get("measured_density"),
            "实测细胞密度 measured_density（×10⁶ cells/mL）",
            minimum=0,
            exclusive_min=True,
            optional=True,
        )
    if "measured_at" in payload:
        fields["measured_at"] = _parse_datetime_or_date(
            payload.get("measured_at"), "计数时间 measured_at"
        )
    if "stock_volume_ml" in payload:
        fields["stock_volume_ml"] = _number(
            payload.get("stock_volume_ml"),
            "可用细胞悬液体积 stock_volume_ml",
            minimum=0,
            exclusive_min=True,
            optional=True,
        )
    if "note" in payload:
        fields["note"] = _text(payload.get("note"), "备注 note", 1000)
    if "operator" in payload:
        fields["operator"] = _text(payload.get("operator"), "操作人 operator", 80)
    if "name" in payload:
        name = _text(payload.get("name"), "方案名称 name", 120)
        if name:
            fields["name"] = name
    return fields


def compute_condition(condition: dict, measured_density: float | None) -> dict:
    """计算一个条件的细胞调整、实际 DNA、PEI 与双管分液。"""
    target = float(condition["target_density"])
    seeded = float(condition["seeded_volume_ml"])
    medium_per_well = float(condition["medium_volume_ml"])
    wells = int(condition["wells"])
    complex_ml = float(condition["complex_volume_ml"])
    overage = float(condition["overage_percent"])
    factor = 1.0 + overage / 100.0
    min_pipette = float(condition["min_pipette_volume_ul"])
    adjust = bool(condition.get("adjust_density", True))
    warnings: list[str] = []
    provisional = measured_density is None

    working_volume = wells * seeded * factor
    if measured_density is None:
        working_density = target
        adjustment = "count_missing"
        stock_volume_ml = working_volume
        medium_to_add_ml = 0.0
        supernatant_removed_ml = 0.0
        warnings.append(
            "尚未录入计数结果，按目标密度暂算；稀释/浓缩与 DNA 均为预览值"
        )
    elif not adjust:
        working_density = float(measured_density)
        adjustment = "no_adjust"
        stock_volume_ml = working_volume
        medium_to_add_ml = 0.0
        supernatant_removed_ml = 0.0
    elif abs(float(measured_density) - target) <= 1e-12:
        working_density = target
        adjustment = "none"
        stock_volume_ml = working_volume
        medium_to_add_ml = 0.0
        supernatant_removed_ml = 0.0
    elif float(measured_density) > target:
        working_density = target
        adjustment = "dilute"
        stock_volume_ml = target * working_volume / float(measured_density)
        medium_to_add_ml = working_volume - stock_volume_ml
        supernatant_removed_ml = 0.0
    else:
        working_density = target
        adjustment = "concentrate"
        stock_volume_ml = target * working_volume / float(measured_density)
        medium_to_add_ml = working_volume
        supernatant_removed_ml = stock_volume_ml - working_volume

    cells_per_well = working_density * seeded * 1_000_000.0
    cells_prepared = working_density * working_volume * 1_000_000.0
    medium_prepared_total_ml = medium_per_well * wells * factor
    host_medium_total_ml = medium_to_add_ml + medium_prepared_total_ml

    plasmid_results = []
    total_dna_ug_per_well = 0.0
    total_dna_stock_ul_per_well = 0.0
    for plasmid in condition.get("plasmids") or []:
        dna_ug_per_well = (
            working_density
            * seeded
            * float(plasmid["dna_ug_per_million_cells"])
        )
        stock_ul_per_well = dna_ug_per_well / float(plasmid["dna_stock_ug_per_ul"])
        dna_ug_prepared = dna_ug_per_well * wells * factor
        stock_ul_prepared = stock_ul_per_well * wells * factor
        if stock_ul_prepared < min_pipette - 1e-9:
            warnings.append(
                f'质粒「{plasmid["name"]}」建议配制总量 {stock_ul_prepared:g} µL '
                f"低于移液下限 {min_pipette:g} µL，可考虑预稀释或增大体系"
            )
        plasmid_results.append(
            {
                "name": plasmid["name"],
                "target_gene": plasmid.get("target_gene", ""),
                "dna_ug_per_million_cells": float(
                    plasmid["dna_ug_per_million_cells"]
                ),
                "dna_stock_ug_per_ul": float(plasmid["dna_stock_ug_per_ul"]),
                "dna_ug_per_well": dna_ug_per_well,
                "dna_stock_volume_ul_per_well": stock_ul_per_well,
                "dna_ug_prepared": dna_ug_prepared,
                "dna_stock_volume_ul_prepared": stock_ul_prepared,
                "note": plasmid.get("note", ""),
            }
        )
        total_dna_ug_per_well += dna_ug_per_well
        total_dna_stock_ul_per_well += stock_ul_per_well

    calculation: dict = {
        "measured_density": measured_density,
        "target_density": target,
        "working_density": working_density,
        "adjustment": adjustment,
        "working_volume_ml": working_volume,
        "cell_stock_volume_ml": stock_volume_ml,
        "medium_to_add_ml": medium_to_add_ml,
        "supernatant_removed_ml": supernatant_removed_ml,
        "cells_per_well": cells_per_well,
        "cells_prepared": cells_prepared,
        "medium_per_well_ml": medium_per_well,
        "medium_prepared_total_ml": medium_prepared_total_ml,
        "host_medium_total_ml": host_medium_total_ml,
        "plasmids": plasmid_results,
        "dna_ug_per_well_total": total_dna_ug_per_well,
        "dna_stock_volume_ul_per_well_total": total_dna_stock_ul_per_well,
        "provisional": provisional,
        "warnings": warnings,
    }

    if total_dna_ug_per_well <= 0 or total_dna_stock_ul_per_well <= 0:
        calculation["error"] = "每个条件至少需要一个质粒，且母液浓度与 DNA 用量必须大于 0"
        calculation["dilution_advice"] = []
        return {**condition, "calculation": calculation}

    effective_dna_stock = total_dna_ug_per_well / total_dna_stock_ul_per_well
    recipe_payload = {
        "vessel_label": condition.get("label") or condition["condition_id"],
        "vessels": wells,
        "cells_per_vessel": cells_per_well,
        "dna_ug_per_vessel": total_dna_ug_per_well,
        "dna_stock_ug_per_ul": effective_dna_stock,
        "pei_stock_mg_per_ml": float(condition["pei_stock_mg_per_ml"]),
        "pei_dna_mass_ratio": float(condition["pei_dna_mass_ratio"]),
        "complex_volume_ml": complex_ml,
        "complex_volume_mode": condition["complex_volume_mode"],
        "dna_diluent_share_percent": float(condition["dna_diluent_share_percent"]),
        "min_pipette_volume_ul": min_pipette,
        "overage_percent": overage,
    }
    try:
        recipe = transfection.calculate(recipe_payload)
    except ValueError as exc:
        calculation["error"] = str(exc)
        calculation["dilution_advice"] = []
        return {**condition, "calculation": calculation}

    per = recipe["per_vessel"]
    prepared = recipe["prepared"]
    total_dna_prepared = prepared["dna_volume_ul"]
    dna_diluent_prepared = prepared["tube_a_diluent_ul"]
    dna_dilution_factor = (
        (total_dna_prepared + dna_diluent_prepared) / total_dna_prepared
        if total_dna_prepared > 0
        else None
    )
    calculation.update(
        {
            "recipe": recipe,
            "dna_ug_prepared_total": prepared["dna_ug"],
            "dna_stock_volume_ul_prepared_total": prepared["dna_volume_ul"],
            "pei_ug_per_well": per["pei_ug"],
            "pei_volume_ul_per_well": per["pei_volume_ul"],
            "pei_ug_prepared": prepared["pei_ug"],
            "pei_volume_ul_prepared": prepared["pei_volume_ul"],
            "complex_volume_ml": complex_ml,
            "complex_volume_mode": condition["complex_volume_mode"],
            "final_volume_ul_per_well": per["final_volume_ul"],
            "final_volume_ul_prepared": prepared["final_volume_ul"],
            "diluent_ul_per_well": per["diluent_volume_ul"],
            "diluent_ul_prepared": prepared["diluent_volume_ul"],
            "dna_tube_diluent_ul_per_well": per["tube_a_diluent_ul"],
            "pei_tube_diluent_ul_per_well": per["tube_b_diluent_ul"],
            "dna_tube_diluent_ul_prepared": prepared["tube_a_diluent_ul"],
            "pei_tube_diluent_ul_prepared": prepared["tube_b_diluent_ul"],
            "dna_tube_volume_ul_prepared": prepared["tube_a_volume_ul"],
            "pei_tube_volume_ul_prepared": prepared["tube_b_volume_ul"],
            "dna_dilution_factor": dna_dilution_factor,
            "dna_diluent_to_stock_ratio": (
                dna_diluent_prepared / total_dna_prepared
                if total_dna_prepared > 0
                else None
            ),
            "dilution_advice": recipe.get("dilution_advice") or [],
            "warnings": warnings + (recipe.get("warnings") or []),
        }
    )
    return {**condition, "calculation": calculation}


def compute_plan(plan: dict) -> dict:
    """计算方案全部条件，并补充方案级合计与库存告警。"""
    computed = dict(plan)
    measured = plan.get("measured_density")
    conditions = []
    total_wells = 0
    total_stock_volume_ml = 0.0
    total_host_medium_ml = 0.0
    total_dna_ug_prepared = 0.0
    total_cells = 0.0
    errors = 0
    provisional = measured is None
    plan_warnings: list[str] = []
    for condition in plan.get("conditions") or []:
        result = compute_condition(condition, measured)
        calculation = result.get("calculation") or {}
        conditions.append(result)
        total_wells += int(condition.get("wells") or 0)
        total_stock_volume_ml += float(calculation.get("cell_stock_volume_ml") or 0)
        total_host_medium_ml += float(calculation.get("host_medium_total_ml") or 0)
        total_cells += float(calculation.get("cells_prepared") or 0)
        total_dna_ug_prepared += float(
            calculation.get("dna_ug_prepared_total") or 0
        )
        if calculation.get("error"):
            errors += 1
            plan_warnings.append(
                f"条件 {condition.get('label') or condition.get('condition_id')}："
                f"{calculation['error']}"
            )
    if provisional:
        plan_warnings.append("尚未录入计数结果，所有条件按目标密度暂算")
    stock_available = plan.get("stock_volume_ml")
    stock_shortfall = 0.0
    if stock_available is not None:
        stock_available = float(stock_available)
        if total_stock_volume_ml > stock_available + 1e-9:
            stock_shortfall = total_stock_volume_ml - stock_available
            plan_warnings.append(
                f"细胞悬液需求 {total_stock_volume_ml:g} mL 超过可用量 "
                f"{stock_available:g} mL（缺 {stock_shortfall:g} mL）"
            )
    computed["conditions"] = conditions
    computed["totals"] = {
        "condition_count": len(conditions),
        "error_count": errors,
        "wells": total_wells,
        "cells_prepared": total_cells,
        "cell_stock_volume_ml": total_stock_volume_ml,
        "host_medium_ml": total_host_medium_ml,
        "dna_ug_prepared": total_dna_ug_prepared,
        "stock_volume_available_ml": stock_available,
        "stock_volume_shortfall_ml": stock_shortfall,
    }
    computed["warnings"] = plan_warnings
    computed["provisional"] = provisional
    return computed


def template_csv() -> str:
    """长表 CSV 导入模板（含一个共转染示例条件）。"""
    header = list(CSV_COLUMNS)
    rows = [
        {
            "condition_id": "A",
            "condition_label": "条件 A",
            "cell_line": "HEK293",
            "target_density_x1e6_per_ml": "0.5",
            "seeded_volume_ml": "2",
            "medium_volume_ml": "2",
            "wells": "3",
            "complex_volume_ml": "0.2",
            "complex_volume_mode": "",
            "dna_diluent_share_percent": "",
            "pei_stock_mg_per_ml": "",
            "pei_dna_mass_ratio": "",
            "overage_percent": "",
            "min_pipette_volume_ul": "",
            "adjust_density": "是",
            "condition_note": "",
            "plasmid_name": "pGFP",
            "target_gene": "GFP",
            "dna_ug_per_million_cells": "0.5",
            "dna_stock_ug_per_ul": "1.0",
            "plasmid_note": "",
        },
        {
            "condition_id": "A",
            "condition_label": "条件 A",
            "cell_line": "HEK293",
            "target_density_x1e6_per_ml": "0.5",
            "seeded_volume_ml": "2",
            "medium_volume_ml": "2",
            "wells": "3",
            "complex_volume_ml": "0.2",
            "complex_volume_mode": "",
            "dna_diluent_share_percent": "",
            "pei_stock_mg_per_ml": "",
            "pei_dna_mass_ratio": "",
            "overage_percent": "",
            "min_pipette_volume_ul": "",
            "adjust_density": "是",
            "condition_note": "",
            "plasmid_name": "pBFP",
            "target_gene": "BFP",
            "dna_ug_per_million_cells": "0.25",
            "dna_stock_ug_per_ul": "1.0",
            "plasmid_note": "",
        },
        {
            "condition_id": "B",
            "condition_label": "条件 B（PEI 3:1）",
            "cell_line": "HEK293",
            "target_density_x1e6_per_ml": "1.0",
            "seeded_volume_ml": "2",
            "medium_volume_ml": "2",
            "wells": "3",
            "complex_volume_ml": "0.2",
            "complex_volume_mode": "final",
            "dna_diluent_share_percent": "50",
            "pei_stock_mg_per_ml": "1.0",
            "pei_dna_mass_ratio": "3.0",
            "overage_percent": "10",
            "min_pipette_volume_ul": "1.0",
            "adjust_density": "是",
            "condition_note": "示例：单质粒",
            "plasmid_name": "pGFP",
            "target_gene": "GFP",
            "dna_ug_per_million_cells": "0.5",
            "dna_stock_ug_per_ul": "1.0",
            "plasmid_note": "",
        },
    ]
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=header, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue()

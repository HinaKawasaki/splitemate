"""SplitMate HTTP API。

端点一览：
  GET  /                        欢迎页（文本）
  GET  /api/health              健康检查
  GET  /api/config              工艺配置（可选 ?date=YYYY-MM-DD 查看某天生效值）
  POST /api/config              修改工艺配置（按 effective_from 生效，带审计字段）
  GET  /api/batches             批次列表（含父批次）
  GET  /api/batches/<batch_id>  单个批次详情 + 谱系 + 动作流水
  GET  /api/passages/due        今天（含逾期）按工艺表传代日推算的待传代批次
  POST /api/passage/calc        只计算：可靠度判定 + 平均密度 + 配方（不写库、不生成标签）
  POST /api/passage             计算 + 记录 + 生成标签（一个事务）
  POST /api/density/plan        细胞用途 → 目标密度（只算不写；算法未接入时 501）
  GET  /api/transfection/defaults DNA/PEI 计算器的 SOP 默认值
  POST /api/transfection/calc   只算 DNA/PEI 用量（不写库）
  POST/GET /api/transfection/runs 保存/列表转染记录（TRANSFECT 动作与快照）
  GET  /api/transfection/runs/<id> 转染记录详情（含配方与读数）
  POST/GET /api/transfection/runs/<id>/measurements 效率/存活率读数
  GET  /api/transfection/runs/<id>/card 可打印操作卡 HTML
  GET  /api/transfection/runs/<id>/labels/<group>/<dna|pei> 管标签 BMP
  GET  /api/label/<filename>    标签图片（?download=1 强制下载）

约定：
  * 业务结果一律 200 + ok 字段；参数错误 400；内部错误 500。
  * 可靠度判定未通过时默认不写库，需要客户端显式传 force=true 才记录。
"""
from __future__ import annotations

import datetime as dt
import functools
import logging
import math
import os
import re
from pathlib import Path
from urllib.parse import urlsplit

from flask import (
    Flask,
    abort,
    current_app,
    jsonify,
    redirect,
    request,
    send_file,
    url_for,
)

import io
import json

import PIL.Image as Image

import density
import functions
import basic_count_page
import density_adjust
import density_adjust_page
import growth_plot
import manage_database as db_module
import pending_counts as pending_module
import page_links
import settings as settings_module
import settings_page
import transfection
import transfection_card
import transfection_plan
import transfection_plan_export
import transfection_plan_page
import project
import project_page
import transfection_process_page

log = logging.getLogger(__name__)

app = Flask(__name__)
app.json.ensure_ascii = True

LABEL_NAME_RE = re.compile(r"^[A-Za-z0-9]{1,32}\.bmp$")

# 允许通过接口修改的工艺键前缀；其余键拒绝，避免写入无意义配置
NUMERIC_CONFIG_PREFIXES = ("seeding.", "qc.", "transfection.")

# 转染配置中的数值范围：(下限, 上限, 下限是否包含)。其余转染数值键必须 > 0。
TRANSFECTION_CONFIG_LIMITS = {
    "transfection.dna_ug_per_vessel": (0, 1000),
    "transfection.dna_stock_ug_per_ul": (0, 1000),
    "transfection.pei_stock_mg_per_ml": (0, 100),
    "transfection.pei_dna_mass_ratio": (0, 100),
    "transfection.complex_volume_ml": (0, 1000),
    "transfection.dna_diluent_share_percent": (0, 100),
    "transfection.min_pipette_volume_ul": (0, 1000),
    "transfection.overage_percent": (0, 100),
}


# --------------------------------------------------------------------------
# 基础工具
# --------------------------------------------------------------------------

def get_db() -> db_module.Database:
    return db_module.get_db()


@app.after_request
def _allow_cross_origin(response):
    """网页版客户端跑在另一个端口（如 8550），取图与调接口都需要跨域头。

    只允许 GET/JSON 这些只读或简单请求，不涉及凭证，便于内网使用。
    """
    response.headers.setdefault("Access-Control-Allow-Origin", "*")
    response.headers.setdefault("Access-Control-Allow-Methods", "GET, POST, PATCH, OPTIONS")
    response.headers.setdefault("Access-Control-Allow-Headers", "Content-Type")
    return response


_API_CJK = re.compile(r"[\u3400-\u9fff]")


def _api_english_error(status: int) -> str:
    return {
        400: "Invalid request",
        401: "Unauthorized",
        403: "Forbidden",
        404: "Not found",
        405: "Method not allowed",
        409: "Conflict",
        422: "Unprocessable entity",
        500: "Internal server error",
    }.get(status, "Request failed")


@app.after_request
def _english_api_errors(response):
    """外部调用 /api 默认返回英文错误；Flet 客户端保留中文详细提示。"""
    if request.path.startswith("/api") and response.is_json:
        response.headers["Content-Type"] = "application/json; charset=utf-8"
    if request.headers.get("X-SplitMate-Client", "").lower() == "flet":
        return response
    if not request.path.startswith("/api"):
        return response
    if not response.is_json or response.status_code < 400:
        return response
    data = response.get_json(silent=True)
    if not isinstance(data, dict):
        return response
    message = data.get("error")
    if data.get("ok") is False and isinstance(message, str) and _API_CJK.search(message):
        data["error"] = _api_english_error(response.status_code)
        response.set_data(
            json.dumps(data, ensure_ascii=True, separators=(",", ":"))
        )
        response.headers["Content-Type"] = "application/json; charset=utf-8"
    return response


@app.errorhandler(404)
def _not_found(error):
    if request.path.startswith("/api"):
        return jsonify({"ok": False, "error": "Not found"}), 404
    return "Not Found", 404, {"Content-Type": "text/html; charset=utf-8"}


@app.errorhandler(405)
def _method_not_allowed(error):
    if request.path.startswith("/api"):
        return jsonify({"ok": False, "error": "Method not allowed"}), 405
    return "Method Not Allowed", 405, {"Content-Type": "text/html; charset=utf-8"}


@app.errorhandler(500)
def _internal_error(error):
    if request.path.startswith("/api"):
        return jsonify({"ok": False, "error": "Internal server error"}), 500
    return "Internal Server Error", 500, {"Content-Type": "text/html; charset=utf-8"}


@app.before_request
def _reload_settings():
    """config.toml 改了就热重载；失败会保留旧配置，不会影响请求。"""
    settings_module.get_settings().reload_if_changed()


def api_route(func):
    """统一把 ValueError 转成 400，其余异常转成 500 并记录。"""

    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        try:
            return func(*args, **kwargs)
        except ValueError as exc:
            return jsonify({"ok": False, "error": str(exc)}), 400
        except Exception as exc:  # noqa: BLE001 - 兜底，避免把堆栈抛给客户端
            log.exception("未处理的接口异常")
            return jsonify({"ok": False, "error": f"服务端内部错误：{exc}"}), 500

    return wrapper


def _payload() -> dict:
    data = request.get_json(silent=True)
    if data is None and request.form:
        data = request.form.to_dict()
    return data or {}


def _parse_counts(value) -> list[float]:
    if value is None:
        raise ValueError("缺少计数值 raw_counts")
    if isinstance(value, str):
        value = value.replace("，", " ").replace(",", " ").split()
    if not isinstance(value, (list, tuple)):
        raise ValueError("raw_counts 必须是数字列表，或空格/逗号分隔的字符串")
    try:
        counts = [float(item) for item in value]
    except (TypeError, ValueError):
        raise ValueError("计数值中包含非数字") from None
    if not counts:
        raise ValueError("计数值不能为空")
    if any(item <= 0 for item in counts):
        raise ValueError("计数值必须为正数")
    return counts


def _parse_positive(value, name: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{name} 必须是数字") from None
    if number <= 0:
        raise ValueError(f"{name} 必须大于 0")
    return number


def _parse_date(value) -> dt.date:
    if value in (None, ""):
        return dt.date.today()
    try:
        return dt.date.fromisoformat(str(value))
    except ValueError:
        raise ValueError(f"日期格式应为 YYYY-MM-DD：{value}") from None


def _round(value, digits: int = 3):
    return None if value is None else round(float(value), digits)


def _config_preview(config: dict, on_date: dt.date) -> dict:
    """工艺参数 + 设备参数的「生效预览」（下次传代 C2 / 标签尺寸与 DPI）。"""
    label_conf = dict(settings_module.get_settings().label)
    return functions.config_preview(config, on_date, label_conf)


# --------------------------------------------------------------------------
# 核心计算
# --------------------------------------------------------------------------

def _compute(payload: dict, counts_override: list[float] | None = None) -> dict:
    """可靠度判定 + 配方计算，不产生任何副作用。"""
    counts = _parse_counts(
        payload.get("raw_counts") if counts_override is None else counts_override
    )
    target_volume = _parse_positive(payload.get("target_volume_ml"), "目标体积 target_volume_ml")
    on_date = _parse_date(payload.get("date"))

    database = get_db()
    process_cfg = database.get_process_configs(on_date=on_date)
    thresholds = functions.thresholds_from_config(process_cfg)

    ok, message = functions.analyze_reliability(counts, thresholds)
    metrics = functions.reliability_metrics(counts)

    raw_target = str(payload.get("target_density") or "").strip()
    if raw_target:
        # 允许单次手动覆盖工艺表，用于特殊实验
        c2 = _parse_positive(raw_target, "目标密度 target_density")
    else:
        c2 = functions.get_c2(on_date, process_cfg)

    recipe = functions.get_passage_recipe(metrics["avg"], c2, target_volume)

    mix_type = str(payload.get("mix_type") or "").strip()
    if not mix_type:
        mix_type = f'{recipe["medium"]:.1f}+{recipe["v1"]:.1f}'

    return {
        "counts": counts,
        "date": on_date.isoformat(),
        "reliability": {
            "ok": bool(ok),
            "level": functions.reliability_level(ok, message),
            "message": message,
            "thresholds": thresholds,
            "metrics": {
                "n": metrics["n"],
                "avg": _round(metrics.get("avg")),
                "min": _round(metrics.get("min")),
                "max": _round(metrics.get("max")),
                "range": _round(metrics.get("range")),
                "rd": _round(metrics.get("rd")),
                "cv": _round(metrics.get("cv")),
            },
        },
        "process": process_cfg,
        "recipe": {
            "c2": _round(c2),
            "v2": _round(target_volume),
            "v1": _round(recipe["v1"]),
            "medium": _round(recipe["medium"]),
            "total": _round(recipe["total"]),
            "feasible": bool(recipe["feasible"]),
            "mix_type": mix_type,
            "additive": str(payload.get("additive") or "").strip(),
            "avg": _round(recipe["avg"]),
        },
    }


def _bottle_specs(payload: dict) -> list[dict]:
    raw = payload.get("bottles")
    if not isinstance(raw, list) or not raw:
        raise ValueError("多瓶传代需要非空的 bottles 列表")
    specs = []
    for index, item in enumerate(raw, 1):
        if not isinstance(item, dict):
            raise ValueError(f"第 {index} 瓶必须是对象")
        specs.append(
            {
                "condition": str(item.get("condition") or "").strip(),
                "target_volume_ml": item.get("target_volume_ml"),
                "target_density": item.get("target_density"),
                "mix_type": str(item.get("mix_type") or "").strip(),
                "additive": str(item.get("additive") or "").strip(),
                "culture_type": str(item.get("culture_type") or "").strip(),
                "note": str(item.get("note") or "").strip(),
            }
        )
    return specs


def _compute_bottles(payload: dict, counts_override: list[float] | None = None) -> dict:
    """多瓶传代：可靠度只算一次，每瓶各自计算 C2 / V1 / 培养基。"""
    counts = _parse_counts(
        payload.get("raw_counts") if counts_override is None else counts_override
    )
    on_date = _parse_date(payload.get("date"))
    specs = _bottle_specs(payload)
    database = get_db()
    process_cfg = database.get_process_configs(on_date=on_date)
    thresholds = functions.thresholds_from_config(process_cfg)
    ok, message = functions.analyze_reliability(counts, thresholds)
    metrics = functions.reliability_metrics(counts)

    bottles = []
    for index, spec in enumerate(specs):
        label = f"第 {index + 1} 瓶"
        target_volume = _parse_positive(
            spec["target_volume_ml"], f"{label}目标体积 target_volume_ml"
        )
        raw_target = str(spec["target_density"] or "").strip()
        if raw_target:
            c2 = _parse_positive(raw_target, f"{label}目标密度 target_density")
        else:
            c2 = functions.get_c2(on_date, process_cfg)
        recipe = functions.get_passage_recipe(metrics["avg"], c2, target_volume)
        mix_type = spec["mix_type"] or f'{recipe["medium"]:.1f}+{recipe["v1"]:.1f}'
        bottles.append(
            {
                "index": index,
                "condition": spec["condition"],
                "culture_type": spec["culture_type"],
                "note": spec["note"],
                "recipe": {
                    "c2": _round(c2),
                    "v2": _round(target_volume),
                    "v1": _round(recipe["v1"]),
                    "medium": _round(recipe["medium"]),
                    "total": _round(recipe["total"]),
                    "feasible": bool(recipe["feasible"]),
                    "mix_type": mix_type,
                    "additive": spec["additive"],
                    "avg": _round(recipe["avg"]),
                },
            }
        )
    return {
        "counts": counts,
        "date": on_date.isoformat(),
        "reliability": {
            "ok": bool(ok),
            "level": functions.reliability_level(ok, message),
            "message": message,
            "thresholds": thresholds,
            "metrics": {
                "n": metrics["n"],
                "avg": _round(metrics.get("avg")),
                "min": _round(metrics.get("min")),
                "max": _round(metrics.get("max")),
                "range": _round(metrics.get("range")),
                "rd": _round(metrics.get("rd")),
                "cv": _round(metrics.get("cv")),
            },
        },
        "process": process_cfg,
        "recipe": bottles[0]["recipe"],
        "bottles": bottles,
    }


def _recipe_to_response(data: dict) -> dict:
    """把 _compute 的中间结构整理成对外的 200 响应体。"""
    recipe = data["recipe"]
    reliability = data["reliability"]
    bottles = data.get("bottles")
    response = {
        "ok": True,
        "date": data["date"],
        "counts": data["counts"],
        "reliability": reliability,
        "recipe": recipe,
        "warnings": [],
    }
    if bottles:
        response["bottles"] = bottles
    if not reliability["ok"]:
        response["warnings"].append(f'可靠度判定未通过：{reliability["message"]}')
    if bottles:
        for bottle in bottles:
            bottle_recipe = bottle["recipe"]
            if not bottle_recipe["feasible"]:
                name = bottle.get("condition") or f'第 {bottle.get("index", 0) + 1} 瓶'
                response["warnings"].append(
                    f'{name}：需要取用的原液体积 {bottle_recipe["v1"]} mL 超过目标体积 '
                    f'{bottle_recipe["v2"]} mL，该配方无解'
                )
    elif not recipe["feasible"]:
        response["warnings"].append(
            f'需要取用的原液体积 {recipe["v1"]} mL 超过目标体积 {recipe["v2"]} mL，'
            "说明实测密度偏低或目标体积偏小，该配方无解"
        )
    return response


def _pending_attempt(
    payload: dict,
    data: dict,
    *,
    cell_line: str,
    passage: int,
    parent_batch_id: str | None,
    operator: str,
    note: str,
    close_parent: bool,
) -> dict:
    """一次未通过尝试的完整快照；复核成功时原样写入正式记录的 params。"""
    return {
        "level": data["reliability"]["level"],
        "message": data["reliability"]["message"],
        "metrics": data["reliability"]["metrics"],
        "thresholds": data["reliability"]["thresholds"],
        "raw_counts": data["counts"],
        "operator": operator,
        "note": note,
        "payload": {
            "target_volume_ml": payload.get("target_volume_ml"),
            "date": data["date"],
            "additive": payload.get("additive") or "",
            "culture_type": payload.get("culture_type") or "",
            "target_density": payload.get("target_density"),
            "mix_type": payload.get("mix_type"),
            "cell_line": cell_line,
            "passage": passage,
            "parent_batch_id": parent_batch_id,
            "operator": operator,
            "note": note,
            "close_parent": bool(close_parent),
            **(
                {"bottles": payload.get("bottles")}
                if payload.get("bottles") is not None
                else {}
            ),
        },
    }


def _public_review(review: dict, attempt_count: int | None = None) -> dict:
    """对外的统计复核摘要（四舍五入，避免浮点长尾）。"""
    ci = review.get("ci") or {}
    metrics = review.get("metrics") or {}
    result = {
        "level": review.get("level"),
        "ci_ok": bool(review.get("ci_ok")),
        "ci_halfwidth": review.get("ci_halfwidth"),
        "ci": {
            "n": ci.get("n"),
            "avg": _round(ci.get("avg"), 6),
            "sd": _round(ci.get("sd"), 6),
            "se": _round(ci.get("se"), 6),
            "t": ci.get("t"),
            "half_width": _round(ci.get("half_width"), 6),
            "relative_half_width": _round(ci.get("relative_half_width"), 6),
            "ci_low": _round(ci.get("ci_low"), 6),
            "ci_high": _round(ci.get("ci_high"), 6),
        },
        "dispersion": review.get("dispersion"),
        "metrics": {
            "n": metrics.get("n"),
            "avg": _round(metrics.get("avg")),
            "min": _round(metrics.get("min")),
            "max": _round(metrics.get("max")),
            "range": _round(metrics.get("range")),
            "rd": _round(metrics.get("rd")),
            "cv": _round(metrics.get("cv")),
        },
        "thresholds": review.get("thresholds"),
    }
    if attempt_count is not None:
        result["attempt_count"] = int(attempt_count)
    return result


def _review_for_session(session_key: str):
    """读取一个临时会话并算出跨实验复核（不写库）。"""
    session = pending_module.get_session(session_key)
    if session is None:
        raise ValueError("待复核会话不存在或已过期")
    attempts = list(session.get("attempts") or [])
    if len(attempts) < pending_module.MIN_ATTEMPTS:
        raise ValueError(
            f"至少需要 {pending_module.MIN_ATTEMPTS} 次未通过尝试才能跨实验统计"
            f"（当前 {len(attempts)} 次）"
        )
    pooled: list[float] = []
    for attempt in attempts:
        pooled.extend(attempt.get("raw_counts") or [])
    latest = attempts[-1]
    payload = dict(latest.get("payload") or {})
    payload["raw_counts"] = pooled
    data = _compute_bottles(payload) if payload.get("bottles") else _compute(payload)
    review = functions.statistical_review(
        pooled,
        functions.thresholds_from_config(data["process"]),
        functions.stat_ci_halfwidth_from_config(data["process"]),
    )
    return session, payload, data, review


def _label_info(label_path: str, label_fields: dict) -> dict:
    filename = Path(label_path).name
    return {
        "filename": filename,
        "fields": label_fields,
        "lines": functions.label_lines(label_fields),
        "url": f"/api/label/{filename}",
        "download_url": f"/api/label/{filename}?download=1",
        "preview_url": f"/api/preview/{filename}",
    }


def _create_multi_passage(payload: dict, data: dict, review: dict | None = None):
    """多瓶传代的记录路径：一个 SPLIT 动作、N 个输出批次、N 个标签。"""
    response = _recipe_to_response(data)
    bottles = data.get("bottles") or []
    if not bottles:
        raise ValueError("多瓶传代没有可记录的瓶")
    if any(not bottle["recipe"]["feasible"] for bottle in bottles):
        response.update({"recorded": False, "batch_id": None, "action_id": None, "label": None})
        return jsonify(response)

    cell_line = str(payload.get("cell_line") or "").strip()
    if not cell_line:
        raise ValueError("缺少细胞系名称 cell_line")
    try:
        passage = int(payload.get("passage"))
    except (TypeError, ValueError):
        raise ValueError("传代代次 passage 必须是整数") from None
    if passage < 0:
        raise ValueError("传代代次 passage 不能为负数")

    close_parent = bool(payload.get("close_parent"))
    operator = str(payload.get("operator") or "").strip()
    note = str(payload.get("note") or "").strip()
    parent_batch_id = str(payload.get("parent_batch_id") or "").strip() or None
    on_date = _parse_date(payload.get("date"))
    database = get_db()
    force = bool(payload.get("force"))

    if parent_batch_id and not database.batch_exists(parent_batch_id):
        raise ValueError(f"父批次不存在：{parent_batch_id}")
    parent_batch = database.get_batch(parent_batch_id) if parent_batch_id else None
    if parent_batch:
        parent_cell_line = str(parent_batch.get("cell_line") or "")
        if parent_cell_line and parent_cell_line != cell_line:
            response["warnings"].append(
                f"细胞系与父批次不一致：父批次为 {parent_cell_line}，本次为 {cell_line}"
            )
        parent_passage = parent_batch.get("passage")
        if parent_passage is not None and passage != int(parent_passage) + 1:
            response["warnings"].append(
                f"代次不连续：父批次 P{parent_passage}，本次 P{passage}"
                f"（按惯例应为 P{int(parent_passage) + 1}）"
            )

    level = data["reliability"]["level"]
    session_key = pending_module.session_key(
        parent_batch_id,
        data["date"],
        cell_line=cell_line,
        passage=passage,
    )
    if review is None and level != "normal" and not force:
        attempt = _pending_attempt(
            payload,
            data,
            cell_line=cell_line,
            passage=passage,
            parent_batch_id=parent_batch_id,
            operator=operator,
            note=note,
            close_parent=close_parent,
        )
        pending = pending_module.add(
            session_key,
            batch_id=parent_batch_id or "",
            count_date=data["date"],
            cell_line=cell_line,
            passage=passage,
            attempt=attempt,
        )
        response.update(
            {
                "recorded": False,
                "batch_id": None,
                "action_id": None,
                "label": None,
                "pending": pending,
                "hint": (
                    "已暂存为待复核尝试；累计 "
                    f"{pending_module.MIN_ATTEMPTS} 次后可在「数据复核」里跨实验统计。"
                    "如确认数据可用，也可在请求中加入 force=true 强制记录"
                ),
            }
        )
        return jsonify(response)

    if review is not None:
        response["statistical_review"] = _public_review(
            review["stats"], review["attempt_count"]
        )
        response["review_session_key"] = review["session_key"]

    if review is not None:
        verdict = "STATISTICAL_REVIEW"
        details = (
            f"统计复核({review['stats']['level']})："
            f"{review['attempt_count']} 次未通过尝试合并"
        )
    elif level == "normal":
        verdict = "OK"
        details = data["reliability"]["message"]
    elif force:
        verdict = "FORCED"
        details = data["reliability"]["message"]
    else:
        verdict = "OK"
        details = data["reliability"]["message"]

    label_paths: list[str] = []
    outputs_for_db: list[dict] = []
    outputs_for_response: list[dict] = []
    reserved_batch_ids: set[str] = set()
    try:
        for bottle in bottles:
            culture_type = bottle.get("culture_type") or ""
            batch_id = database.generate_batch_id(
                cell_line,
                passage,
                on_date,
                culture_type=culture_type,
                operator=operator,
                reserved=reserved_batch_ids,
            )
            reserved_batch_ids.add(batch_id)
            label_fields = {
                "cell_line": cell_line,
                "passage": passage,
                "batch_id": batch_id,
                "mix_type": bottle["recipe"]["mix_type"],
                "volume": _round(bottle["recipe"]["v2"], 1),
                "additive": bottle["recipe"]["additive"],
            }
            label_path = functions.create_label(
                label_fields, settings_module.get_settings().label
            )
            label_paths.append(label_path)
            outputs_for_db.append(
                {
                    "batch_id": batch_id,
                    "cell_line": cell_line,
                    "passage": passage,
                    "note": bottle.get("note") or note,
                    "condition": bottle.get("condition") or "",
                    "culture_type": culture_type,
                    "c2": bottle["recipe"]["c2"],
                    "v2": bottle["recipe"]["v2"],
                    "v1": bottle["recipe"]["v1"],
                    "medium_volume": bottle["recipe"]["medium"],
                    "mix_type": bottle["recipe"]["mix_type"],
                    "additive": bottle["recipe"]["additive"],
                    "label_path": label_path,
                    "label_fields": label_fields,
                }
            )
            outputs_for_response.append(
                {
                    "batch_id": batch_id,
                    "condition": bottle.get("condition") or "",
                    "culture_type": culture_type,
                    "note": bottle.get("note") or "",
                    "recipe": bottle["recipe"],
                    "label": _label_info(label_path, label_fields),
                }
            )
    except Exception:
        for path in label_paths:
            Path(path).unlink(missing_ok=True)
        raise

    params = {
        "multi_bottle": True,
        "forced": (level != "normal") and force and review is None,
        "outputs": [
            {
                "batch_id": item["batch_id"],
                "condition": item["condition"],
                "c2": item["c2"],
                "v2": item["v2"],
                "v1": item["v1"],
                "medium_volume": item["medium_volume"],
                "mix_type": item["mix_type"],
                "additive": item["additive"],
                "culture_type": item["culture_type"],
                "label_path": item["label_path"],
            }
            for item in outputs_for_db
        ],
    }
    if review is not None:
        params["statistical_review"] = {
            "session_key": review["session_key"],
            "attempt_count": review["attempt_count"],
            "attempts": review["attempts"],
            "result": _public_review(review["stats"], review["attempt_count"]),
        }

    try:
        action_id = database.record_passage_multi(
            parent_batch_id=parent_batch_id,
            close_parent=close_parent,
            counts=data["counts"],
            metrics=data["reliability"]["metrics"],
            verdict=verdict,
            details=details,
            outputs=outputs_for_db,
            params=params,
            action_date=on_date,
            operator=operator,
            note=note,
        )
    except Exception:
        for path in label_paths:
            Path(path).unlink(missing_ok=True)
        raise

    if review is not None:
        pending_module.clear(review["session_key"])
    elif force and level != "normal":
        pending_module.remove_attempt(session_key, raw_counts=data["counts"])

    response.update(
        {
            "recorded": True,
            "action_id": action_id,
            "parent_batch_id": parent_batch_id,
            "batch_id": outputs_for_response[0]["batch_id"],
            "label": outputs_for_response[0]["label"],
            "outputs": outputs_for_response,
        }
    )
    return jsonify(response)


# --------------------------------------------------------------------------
# 页面与健康检查
# --------------------------------------------------------------------------

@app.get("/")
def index():
    return (
        "Welcome to SplitMate!<br>"
        '<a href="/settings">工艺设置</a> · '
        '<a href="/projects">项目</a> · '
        '<a href="/transfection/plans">转染实验方案</a> · '
        f'<a href="{page_links.api_base_url()}/api/health">健康检查</a> · '
        "设计文档见 docs/software_engineering_class/02-设计文档.md"
    )


@app.get("/api")
@app.get("/api/")
def api_root_index():
    return jsonify(
        {
            "ok": True,
            "service": "SplitMate API",
            "version": functions.VERSION,
            "api": "/api",
            "health": "/api/health",
            "endpoints": sorted(
                {
                    rule.rule
                    for rule in current_app.url_map.iter_rules()
                    if rule.rule.startswith("/api")
                }
            ),
        }
    )


@app.get("/api/health")
@api_route
def health():
    database = get_db()
    label_conf = settings_module.get_settings().label
    return jsonify(
        {
            "ok": True,
            "version": functions.VERSION,
            "db": str(database.path),
            "db_batches": len(database.list_batches(limit=1000)),
            "label": {
                "dpi": label_conf["dpi"],
                "size_mm": [label_conf["width_mm"], label_conf["height_mm"]],
                "out_dir": str(label_conf["out_dir"]),
            },
            "server_time": dt.datetime.now().isoformat(timespec="seconds"),
        }
    )


# --------------------------------------------------------------------------
# 工艺配置
# --------------------------------------------------------------------------

@app.get("/api/config")
@api_route
def get_config():
    on_date = _parse_date(request.args.get("date"))
    config = get_db().get_process_configs(on_date=on_date)
    return jsonify(
        {
            "ok": True,
            "date": on_date.isoformat(),
            "config": config,
            "preview": _config_preview(config, on_date),
            "note": "这些是示例初始值，请按本实验室工艺修改",
        }
    )


def _validate_config_items(items: dict) -> dict:
    cleaned: dict = {}
    for raw_key, raw_value in items.items():
        key = str(raw_key).strip()
        if not key:
            raise ValueError("配置项 key 不能为空")
        if key == "transfection.vessel_label":
            label = str(raw_value).strip()
            if len(label) > 80:
                raise ValueError("转染容器/板型名称不能超过 80 个字符")
            cleaned[key] = label
            continue
        if key == "transfection.complex_volume_mode":
            mode = str(raw_value).strip().lower()
            if mode not in transfection.COMPLEX_VOLUME_MODES:
                raise ValueError(
                    "转染复合物体积口径只能是 final（最终总体积）或 "
                    "per_tube（每管稀释液）"
                )
            cleaned[key] = mode
            continue
        if key.startswith("transfection.") and key not in TRANSFECTION_CONFIG_LIMITS:
            raise ValueError(f"未知的转染配置项：{key}")
        if key.startswith(NUMERIC_CONFIG_PREFIXES):
            try:
                value = float(raw_value)
            except (TypeError, ValueError):
                raise ValueError(f"配置项 {key} 必须是数字：{raw_value}") from None
            if key.startswith("seeding.c2.") and not 0 < value < 10:
                raise ValueError(f"接种密度 {key}={value} 超出合理范围 (0, 10)")
            if key.startswith("qc.") and not 0 <= value <= 1:
                raise ValueError(f"QC 阈值 {key}={value} 超出合理范围 [0, 1]")
            if key == "qc.ci.halfwidth" and not 0 < value <= 1:
                raise ValueError(f"统计复核 CI 半宽 {key}={value} 必须在 (0, 1] 内")
            if key in TRANSFECTION_CONFIG_LIMITS:
                _, upper = TRANSFECTION_CONFIG_LIMITS[key]
                if key in (
                    "transfection.overage_percent",
                    "transfection.dna_diluent_share_percent",
                ):
                    if not 0 <= value <= upper:
                        raise ValueError(
                            f"转染参数 {key}={value} 超出合理范围 [0, {upper:g}]"
                        )
                elif not 0 < value <= upper:
                    raise ValueError(
                        f"转染参数 {key}={value} 超出合理范围 (0, {upper:g}]"
                    )
            cleaned[key] = value
        else:
            cleaned[key] = str(raw_value)
    return cleaned


@app.post("/api/config")
@api_route
def update_config():
    payload = _payload()
    items = payload.get("items") or payload.get("config") or {}
    if isinstance(items, list):
        # 兼容 [{"key": ..., "value": ...}] 形式
        try:
            items = {item["key"]: item["value"] for item in items}
        except (KeyError, TypeError):
            raise ValueError("items 列表中的每一项都必须包含 key 与 value") from None
    if not isinstance(items, dict) or not items:
        raise ValueError("没有需要更新的配置项（items）")

    cleaned = _validate_config_items(items)
    effective_from = _parse_date(payload.get("effective_from"))
    updated_by = str(payload.get("updated_by") or "").strip()

    database = get_db()

    # 用合并后的值做一次整体校验，防止把 rd.normal 改成大于 rd.warn
    merged = database.get_process_configs(on_date=effective_from)
    merged.update({key: str(value) for key, value in cleaned.items()})
    functions.thresholds_from_config(merged)  # 阈值顺序不合法会抛 ValueError

    database.set_process_configs(cleaned, effective_from=effective_from, updated_by=updated_by)
    log.info("工艺配置已更新 %s（生效日期 %s，操作人 %s）", cleaned, effective_from, updated_by or "-")

    config_after = database.get_process_configs(on_date=effective_from)
    return jsonify(
        {
            "ok": True,
            "effective_from": effective_from.isoformat(),
            "updated": {key: str(value) for key, value in cleaned.items()},
            "config": config_after,
            "preview": _config_preview(config_after, effective_from),
        }
    )


@app.post("/api/batch-id/preview")
@api_route
def preview_batch_id():
    """按模板预览下一个批次号（不写库），方便调模板时立刻看到效果。"""
    payload = _payload()
    database = get_db()
    on_date = _parse_date(payload.get("date"))
    operator = str(payload.get("operator") or "").strip()
    template = str(payload.get("template") or "").strip() or database.get_batch_template(
        operator, on_date
    )
    cell_line = str(payload.get("cell_line") or "CELL_LINE_X").strip()
    try:
        passage = int(payload.get("passage") or 1)
    except (TypeError, ValueError):
        raise ValueError("passage 必须是整数") from None

    next_id = database.generate_batch_id(
        cell_line,
        passage,
        on_date,
        template=template,
        culture_type=str(payload.get("culture_type") or "").strip(),
        operator=operator,
    )
    return jsonify(
        {
            "ok": True,
            "template": template,
            "fields": db_module.validate_batch_template(template),
            "available_fields": list(db_module.BATCH_ID_FIELDS),
            "next_id": next_id,
        }
    )


# --------------------------------------------------------------------------
# 批次
# --------------------------------------------------------------------------

@app.get("/api/batches")
@api_route
def list_batches():
    status = request.args.get("status") or None
    try:
        limit = int(request.args.get("limit", 200))
    except ValueError:
        raise ValueError("limit 必须是整数") from None
    batches = get_db().list_batches(status=status, limit=max(1, min(limit, 1000)))
    return jsonify({"ok": True, "count": len(batches), "batches": batches})


@app.get("/api/batches/<batch_id>")
@api_route
def get_batch(batch_id: str):
    database = get_db()
    batch = database.get_batch(batch_id)
    if batch is None:
        return jsonify({"ok": False, "error": f"批次不存在：{batch_id}"}), 404
    return jsonify(
        {
            "ok": True,
            "batch": batch,
            "lineage": database.get_lineage(batch_id),
            "actions": database.list_actions(batch_id=batch_id, limit=50),
            "records": database.get_passage_records_for_batch(batch_id),
        }
    )


@app.patch("/api/batches/<batch_id>")
@api_route
def update_batch(batch_id: str):
    payload = _payload()
    status = str(payload.get("status") or "").strip().upper()
    if not status:
        raise ValueError("缺少 status")
    note = payload.get("note")
    updated = get_db().update_batch_status(batch_id, status, note)
    if not updated:
        return jsonify({"ok": False, "error": f"批次不存在：{batch_id}"}), 404
    return jsonify({"ok": True, "batch": get_db().get_batch(batch_id)})


@app.get("/api/tree/<batch_id>")
@api_route
def get_tree(batch_id: str):
    try:
        depth = int(request.args.get("depth", 10))
    except ValueError:
        raise ValueError("depth 必须是整数") from None
    tree = get_db().get_tree(batch_id, max_depth=max(1, min(depth, 50)))
    return jsonify({"ok": True, **tree})


@app.get("/api/passages/due")
@api_route
def passages_due():
    """返回今天需要传代的 ACTIVE 批次。

    传代日来自 process_config 中显式配置了 C2 的星期（与设置页
    「下次传代」使用同一套规则）；不额外引入默认培养周期。
    """
    database = get_db()
    on_date = _parse_date(request.args.get("date"))
    config = database.get_process_configs(on_date=on_date)
    batches = database.list_batches(status="ACTIVE", limit=1000)
    due = functions.due_passages(batches, config, on_date=on_date)
    return jsonify(
        {
            "ok": True,
            "on_date": on_date.isoformat(),
            "passage_weekdays": functions.configured_passage_weekdays(config),
            "count": len(due),
            "batches": due,
        }
    )


# --------------------------------------------------------------------------
# 细胞用途 → 目标密度
# --------------------------------------------------------------------------

@app.post("/api/density/plan")
@api_route
def density_plan():
    """只算不写：把「对数期范围 / 期望密度 / 间隔」交给算法，返回建议 C2。

    算法未接入时返回 **501**（而不是 500），并带上归一化后的输入，
    客户端据此显示「算法待接入」，不会误以为是自己填错了。
    """
    payload = _payload()
    inputs = density.normalize_inputs(payload)
    try:
        result = density.compute_target_density(dict(inputs))
    except NotImplementedError as exc:
        return (
            jsonify(
                {
                    "ok": False,
                    "algorithm_ready": False,
                    "error": str(exc),
                    "inputs": density.public_inputs(inputs),
                    "warnings": inputs.get("warnings") or [],
                }
            ),
            501,
        )
    merged = density.merge_result(inputs, result)
    return jsonify({"ok": True, "algorithm_ready": True, **merged})


# --------------------------------------------------------------------------
# DNA/PEI 转染用量计算（只算不写）
# --------------------------------------------------------------------------

@app.get("/api/transfection/defaults")
@api_route
def transfection_defaults():
    """返回某天生效的转染 SOP 默认值，供计算器预填。"""
    on_date = _parse_date(request.args.get("date"))
    config = get_db().get_process_configs(prefix="transfection.", on_date=on_date)
    defaults = transfection.defaults_from_config(config)
    return jsonify(
        {
            "ok": True,
            "date": on_date.isoformat(),
            "defaults": defaults,
            "presets": transfection.list_presets(),
        }
    )


def _merge_transfection_payload(payload: dict, defaults: dict) -> tuple[dict, list, list]:
    """SOP 默认值 → 板型预设 → 显式字段，后者覆盖前者。

    返回合并后的输入，以及分别来自 SOP 默认值与预设的字段名。
    """
    preset_id = str(payload.get("preset") or "").strip()
    preset = transfection.preset_values(preset_id) if preset_id else {}

    explicit = {
        field: payload[field]
        for field in list(defaults) + ["vessels", "cells_per_vessel"]
        if field in payload
        and payload[field] is not None
        and not (isinstance(payload[field], str) and not payload[field].strip())
    }
    merged = dict(defaults)
    merged.update(preset)
    merged.update(explicit)

    preset_used = [field for field in preset if field not in explicit]
    defaults_used = [
        field for field in defaults if field not in explicit and field not in preset
    ]
    return merged, defaults_used, preset_used


TRANSFECTION_RECIPE_KEYS = (
    "per_vessel",
    "requested",
    "prepared",
    "units",
    "warnings",
    "dilution_advice",
)


def _payload_bool(value, default: bool = True) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if not text:
        return default
    return text not in ("0", "false", "no", "off")


def _resolve_transfection(payload: dict) -> dict:
    """解析一次转染请求：读当天 SOP → 应用预设与显式字段 → 计算。"""
    on_date = _parse_date(payload.get("date"))
    database = get_db()
    config = database.get_process_configs(prefix="transfection.", on_date=on_date)
    defaults = transfection.defaults_from_config(config)
    merged, defaults_used, preset_used = _merge_transfection_payload(payload, defaults)
    preset_id = str(payload.get("preset") or "").strip() or None
    groups = payload.get("groups")
    if groups:
        result = transfection.calculate_groups(merged, groups)
    else:
        result = transfection.calculate(merged)
    result["date"] = on_date.isoformat()
    result["defaults_used"] = defaults_used
    result["preset_used"] = preset_used
    result["preset"] = preset_id
    return {
        "date": on_date,
        "config": config,
        "defaults": defaults,
        "merged": merged,
        "defaults_used": defaults_used,
        "preset_used": preset_used,
        "preset": preset_id,
        "groups_payload": groups,
        "result": result,
    }


@app.post("/api/transfection/calc")
@api_route
def transfection_calc():
    """只算 DNA/PEI 用量：不写库、不生成标签、不改变批次。"""
    payload = _payload()
    return jsonify({"ok": True, **_resolve_transfection(payload)["result"]})


def _transfection_record_groups(resolution: dict) -> list[dict]:
    """把单组/分组计算结果整理成要落库的组列表。"""
    result = resolution["result"]
    if "groups" in result:
        return [
            {
                "label": group.get("label", ""),
                "inputs": group.get("inputs") or {},
                "recipe": {
                    key: group[key]
                    for key in TRANSFECTION_RECIPE_KEYS
                    if key in group
                },
            }
            for group in result["groups"]
        ]
    inputs = result.get("inputs") or {}
    label = str(inputs.get("vessel_label") or "").strip() or "全部"
    return [
        {
            "label": label,
            "inputs": inputs,
            "recipe": {
                key: result[key]
                for key in TRANSFECTION_RECIPE_KEYS
                if key in result
            },
        }
    ]


def _parse_percent_values(value, label: str) -> list[float]:
    """解析效率/存活率重复值：单个数字、数组，或空格/逗号分隔的字符串。"""
    if value is None or (isinstance(value, str) and not value.strip()):
        return []
    if isinstance(value, str):
        items = value.replace("，", " ").replace(",", " ").split()
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        items = [value]
    elif isinstance(value, (list, tuple)):
        items = list(value)
    else:
        raise ValueError(f"{label}必须是数字、数字列表，或空格/逗号分隔的字符串")
    if len(items) > 50:
        raise ValueError(f"{label}最多 50 个重复值")
    try:
        numbers = [float(item) for item in items]
    except (TypeError, ValueError):
        raise ValueError(f"{label}中包含非数字") from None
    for number in numbers:
        if not math.isfinite(number):
            raise ValueError(f"{label}必须是有限数字")
        if not 0 <= number <= 100:
            raise ValueError(f"{label}必须在 0–100 之间")
    return numbers


def _parse_measurement_time(value) -> tuple[str, dt.date]:
    """测量时间缺省为当前时间；返回规范化 ISO 字符串与用于 QC 的日期。"""
    if value in (None, ""):
        now = dt.datetime.now()
        return now.isoformat(timespec="seconds"), now.date()
    try:
        parsed = dt.datetime.fromisoformat(str(value).strip())
    except ValueError:
        raise ValueError(
            "测量时间 measured_at 应为 ISO 日期或时间（如 2026-12-30T18:00:00）"
        ) from None
    return parsed.isoformat(timespec="seconds"), parsed.date()


def _measurement_qc(values: list[float], thresholds: dict) -> tuple[dict, str]:
    """复用传代的 RD/CV 判据，返回指标与 NORMAL/WARNING/ERROR。"""
    if not values:
        return {}, ""
    metrics = dict(functions.reliability_metrics(values))
    ok, message = functions.analyze_reliability(values, thresholds)
    level = functions.reliability_level(ok, message)
    metrics["message"] = message
    verdict = {"normal": "NORMAL", "warning": "WARNING", "error": "ERROR"}[level]
    return metrics, verdict


@app.post("/api/transfection/runs")
@api_route
def record_transfection_run():
    """保存一次转染：显式动作 + 配方快照 + 可选转染后批次。"""
    payload = _payload()
    resolution = _resolve_transfection(payload)
    database = get_db()

    batch_id = str(payload.get("batch_id") or "").strip()
    if not batch_id:
        raise ValueError("缺少来源批次 batch_id")
    source = database.get_batch(batch_id)
    if source is None:
        raise ValueError(f"来源批次不存在：{batch_id}")

    operator = str(payload.get("operator") or "").strip()
    note = str(payload.get("note") or "").strip()
    dna_lot = str(payload.get("dna_lot") or "").strip()
    pei_lot = str(payload.get("pei_lot") or "").strip()
    if len(dna_lot) > 80 or len(pei_lot) > 80:
        raise ValueError("试剂批号不能超过 80 个字符")
    create_output = _payload_bool(payload.get("create_output"), True)

    output_batch_id = None
    if create_output:
        if source.get("passage") is None:
            raise ValueError(
                "来源批次缺少代次，无法生成转染后批次；可关闭「转染后建立新批次」"
            )
        output_batch_id = database.generate_batch_id(
            source["cell_line"],
            source["passage"],
            on_date=resolution["date"],
            culture_type="TX",
            operator=operator,
        )

    group_rows = _transfection_record_groups(resolution)
    merged = resolution["merged"]
    vessel_label = str(merged.get("vessel_label") or "").strip()
    total_vessels = sum(
        float((group.get("inputs") or {}).get("vessels") or 0)
        for group in group_rows
    )
    summary = (
        f"转染 {vessel_label or '未注明板型'}，{len(group_rows)} 组，"
        f"共 {total_vessels:g} 孔"
    )
    action_note = f"{summary}；{note}" if note else summary
    config_snapshot = {
        "date": resolution["date"].isoformat(),
        "defaults": resolution["defaults"],
        "preset": resolution["preset"],
        "defaults_used": resolution["defaults_used"],
        "preset_used": resolution["preset_used"],
        "base_inputs": dict(merged),
    }

    record = database.record_transfection(
        batch_id=batch_id,
        output_batch_id=output_batch_id,
        vessel_label=vessel_label,
        performed_at=resolution["date"],
        operator=operator,
        note=note,
        action_note=action_note,
        dna_lot=dna_lot,
        pei_lot=pei_lot,
        config_snapshot=config_snapshot,
        groups=group_rows,
    )
    run = database.get_transfection_run(record["run_id"])
    run["batch"] = source
    if output_batch_id:
        run["output_batch"] = database.get_batch(output_batch_id)
    return jsonify(
        {
            "ok": True,
            "recorded": True,
            "run": run,
            "result": resolution["result"],
            **record,
        }
    )


@app.get("/api/transfection/runs")
@api_route
def list_transfection_runs():
    """转染记录摘要列表；可选按来源/输出批次过滤。"""
    batch_id = str(request.args.get("batch_id") or "").strip() or None
    try:
        limit = int(request.args.get("limit", 20))
    except ValueError:
        raise ValueError("limit 必须是整数") from None
    runs = get_db().list_transfection_runs(
        batch_id=batch_id, limit=max(1, min(limit, 200))
    )
    return jsonify({"ok": True, "count": len(runs), "runs": runs})


@app.get("/api/transfection/runs/<int:run_id>")
@api_route
def get_transfection_run(run_id: int):
    """单条转染记录（含配方快照与来源/输出批次）。"""
    database = get_db()
    run = database.get_transfection_run(run_id)
    if run is None:
        return jsonify({"ok": False, "error": f"转染记录不存在：{run_id}"}), 404
    run["batch"] = database.get_batch(run["batch_id"])
    if run.get("output_batch_id"):
        run["output_batch"] = database.get_batch(run["output_batch_id"])
    run["measurements"] = database.list_transfection_measurements(run_id)
    return jsonify({"ok": True, "run": run})


def _label_number(value) -> str:
    if value is None or value == "":
        return "-"
    try:
        return f"{float(value):.4g}"
    except (TypeError, ValueError):
        return "-"


@app.get("/transfection/runs/<int:run_id>/card")
def get_transfection_card(run_id: int):
    """转染操作卡（可打印 HTML，只读快照）。"""
    database = get_db()
    run = database.get_transfection_run(run_id)
    if run is None:
        return jsonify({"ok": False, "error": f"转染记录不存在：{run_id}"}), 404
    run["batch"] = database.get_batch(run["batch_id"])
    if run.get("output_batch_id"):
        run["output_batch"] = database.get_batch(run["output_batch_id"])
    html = transfection_card.render(run)
    return html, 200, {"Content-Type": "text/html; charset=utf-8"}


@app.get("/api/transfection/runs/<int:run_id>/labels/<int:group_id>/<tube>")
@api_route
def get_transfection_tube_label(run_id: int, group_id: int, tube: str):
    """DNA/PEI 管标签 BMP；复用现有标签尺寸、DPI 与字体。"""
    tube_key = str(tube).strip().lower()
    if tube_key not in ("dna", "pei"):
        raise ValueError("tube 只能是 dna 或 pei")
    database = get_db()
    run = database.get_transfection_run(run_id)
    if run is None:
        return jsonify({"ok": False, "error": f"转染记录不存在：{run_id}"}), 404
    group = next(
        (
            item
            for item in (run.get("groups") or [])
            if int(item.get("group_id")) == int(group_id)
        ),
        None,
    )
    if group is None:
        return jsonify({"ok": False, "error": f"分组不存在：{group_id}"}), 404
    prepared = (group.get("recipe") or {}).get("prepared") or {}
    if not prepared:
        raise ValueError("该分组没有可用的配方快照")
    label = str(group.get("label") or "").strip() or "全部"
    if len(label) > 12:
        label = label[:11] + "…"
    if tube_key == "dna":
        lines = [
            f"TX#{run_id} {label} DNA",
            f"DNA {_label_number(prepared.get('dna_volume_ul'))}µL",
            f"稀释 {_label_number(prepared.get('tube_a_diluent_ul'))}µL",
        ]
    else:
        lines = [
            f"TX#{run_id} {label} PEI",
            f"PEI {_label_number(prepared.get('pei_volume_ul'))}µL",
            f"稀释 {_label_number(prepared.get('tube_b_diluent_ul'))}µL",
        ]
    data = functions.label_bmp(lines, dict(settings_module.get_settings().label))
    return send_file(
        io.BytesIO(data),
        mimetype="image/bmp",
        as_attachment=request.args.get("download") == "1",
        download_name=f"tx{run_id}-g{group_id}-{tube_key}.bmp",
        max_age=0,
    )


@app.post("/api/transfection/runs/<int:run_id>/measurements")
@api_route
def create_transfection_measurement(run_id: int):
    """记录转染效率/存活率（可带重复孔），复用 RD/CV 判据做重复孔 QC。"""
    payload = _payload()
    database = get_db()
    run = database.get_transfection_run(run_id)
    if run is None:
        return jsonify({"ok": False, "error": f"转染记录不存在：{run_id}"}), 404
    groups = run.get("groups") or []
    raw_group_id = payload.get("group_id")
    if raw_group_id in (None, ""):
        if len(groups) != 1:
            raise ValueError("缺少分组 group_id")
        group_id = int(groups[0]["group_id"])
    else:
        try:
            group_id = int(raw_group_id)
        except (TypeError, ValueError):
            raise ValueError("分组 group_id 必须是整数") from None
    if not any(int(item.get("group_id")) == group_id for item in groups):
        raise ValueError(f"分组不存在或不属于该转染记录：{group_id}")

    ef_values = _parse_percent_values(
        payload.get("efficiency_values"), "转染效率 efficiency_values"
    )
    vi_values = _parse_percent_values(
        payload.get("viability_values"), "存活率 viability_values"
    )
    if not ef_values and not vi_values:
        raise ValueError("转染效率与存活率至少填一项")

    measured_at, measured_date = _parse_measurement_time(payload.get("measured_at"))
    raw_hours = payload.get("hours_after")
    hours_after = (
        None
        if raw_hours in (None, "")
        else _parse_positive(raw_hours, "转染后小时数 hours_after")
    )
    thresholds = functions.thresholds_from_config(
        database.get_process_configs(on_date=measured_date)
    )
    ef_metrics, ef_verdict = _measurement_qc(ef_values, thresholds)
    vi_metrics, vi_verdict = _measurement_qc(vi_values, thresholds)
    method = str(payload.get("method") or "").strip()
    if len(method) > 120:
        raise ValueError("测量方法不能超过 120 个字符")
    measurement = database.record_transfection_measurement(
        run_id=run_id,
        group_id=group_id,
        measured_at=measured_at,
        hours_after=hours_after,
        efficiency_values=ef_values,
        viability_values=vi_values,
        efficiency_metrics=ef_metrics,
        viability_metrics=vi_metrics,
        efficiency_verdict=ef_verdict,
        viability_verdict=vi_verdict,
        method=method,
        note=str(payload.get("note") or "").strip(),
        operator=str(payload.get("operator") or "").strip(),
    )
    return jsonify({"ok": True, "measurement": measurement})


@app.get("/api/transfection/runs/<int:run_id>/measurements")
@api_route
def list_transfection_measurements(run_id: int):
    """列出一次转染的全部效率/存活率测量。"""
    database = get_db()
    run = database.get_transfection_run(run_id)
    if run is None:
        return jsonify({"ok": False, "error": f"转染记录不存在：{run_id}"}), 404
    measurements = database.list_transfection_measurements(run_id)
    return jsonify(
        {"ok": True, "count": len(measurements), "measurements": measurements}
    )


# --------------------------------------------------------------------------
# 转染实验方案（方案列表、导入、计数更新、操作指导表）
# --------------------------------------------------------------------------

PLAN_FORM_FIELDS = (
    "name",
    "planned_at",
    "cell_line",
    "operator",
    "note",
    "measured_density",
    "measured_at",
    "stock_volume_ml",
    "csv_text",
) + transfection_plan.PLAN_SETTING_FIELDS


def _plan_defaults(on_date=None) -> dict:
    day = _parse_date(on_date)
    config = get_db().get_process_configs(prefix="transfection.", on_date=day)
    defaults = transfection.defaults_from_config(config)
    return {
        key: defaults.get(key) for key in transfection_plan.PLAN_SETTING_FIELDS
    }


def _web_home_url() -> str:
    """主界面（Flet 网页客户端）地址；服务端页面上的「返回首页」应回到这里。

    服务端页面跑在 API 端口（默认 8010），主界面在网页端口（默认 8550）。
    可用 SPLITEMATE_WEB_URL 显式覆盖（例如反代场景）。
    """
    explicit = os.environ.get("SPLITEMATE_WEB_URL", "").strip()
    if explicit:
        return explicit.rstrip("/") + "/"
    parts = urlsplit(request.host_url)
    host = parts.hostname or "127.0.0.1"
    if ":" in host:
        host = f"[{host}]"
    port = os.environ.get("SPLITEMATE_WEB_PORT", "8550").strip() or "8550"
    return f"{parts.scheme or 'http'}://{host}:{port}/"


def _decode_csv_bytes(data: bytes) -> str:
    if len(data) > 5 * 1024 * 1024:
        raise ValueError("CSV 文件过大（上限 5 MB）")
    for encoding in ("utf-8-sig", "gb18030", "utf-8"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ValueError("CSV 文件编码无法识别，请另存为 UTF-8 或 GBK 编码后再导入")


def _read_uploaded_csv(fallback_text: str = "", field_name: str = "file") -> str:
    uploaded = request.files.get(field_name)
    if uploaded is not None and uploaded.filename:
        data = uploaded.read()
        if data:
            return _decode_csv_bytes(data)
    return str(fallback_text or "")


def _get_computed_plan(plan_id: int):
    database = get_db()
    plan = database.get_transfection_plan(plan_id)
    if plan is None:
        return None
    if plan.get("project_id"):
        plan["project"] = database.get_project(plan["project_id"])
    if plan.get("group_id"):
        plan["group"] = database.get_project_group(plan["group_id"])
    return transfection_plan.compute_plan(plan)


def _plan_run_groups(computed_plan: dict) -> list[dict]:
    """把计算后的方案条件转成转染记录的分组（含共转染质粒与细胞调整）。"""
    groups = []
    for condition in computed_plan.get("conditions") or []:
        calc = condition.get("calculation") or {}
        if calc.get("error"):
            raise ValueError(
                f"条件 {condition.get('label') or condition.get('condition_id')} "
                f"配方错误：{calc['error']}"
            )
        standard_recipe = calc.get("recipe")
        if not standard_recipe:
            raise ValueError("方案条件缺少可保存的配方")
        recipe = dict(standard_recipe)
        recipe["warnings"] = list(calc.get("warnings") or [])
        plan_calc = dict(calc)
        plan_calc.pop("recipe", None)
        recipe["plan_calculation"] = plan_calc
        total_dna_ug = float(calc.get("dna_ug_per_well_total") or 0.0)
        total_dna_ul = float(
            calc.get("dna_stock_volume_ul_per_well_total") or 0.0
        )
        inputs = {
            "plan_id": computed_plan.get("plan_id"),
            "condition_id": condition.get("condition_id"),
            "vessel_label": condition.get("label") or condition.get("condition_id"),
            "vessels": condition.get("wells"),
            "cells_per_vessel": calc.get("cells_per_well"),
            "dna_ug_per_vessel": total_dna_ug,
            "dna_stock_ug_per_ul": (
                total_dna_ug / total_dna_ul if total_dna_ul else 0.0
            ),
            "pei_stock_mg_per_ml": condition.get("pei_stock_mg_per_ml"),
            "pei_dna_mass_ratio": condition.get("pei_dna_mass_ratio"),
            "complex_volume_ml": condition.get("complex_volume_ml"),
            "complex_volume_mode": condition.get("complex_volume_mode"),
            "dna_diluent_share_percent": condition.get("dna_diluent_share_percent"),
            "min_pipette_volume_ul": condition.get("min_pipette_volume_ul"),
            "overage_percent": condition.get("overage_percent"),
            "target_density": condition.get("target_density"),
            "measured_density": computed_plan.get("measured_density"),
            "working_density": calc.get("working_density"),
            "seeded_volume_ml": condition.get("seeded_volume_ml"),
            "medium_volume_ml": condition.get("medium_volume_ml"),
            "adjust_density": condition.get("adjust_density"),
            "adjustment": calc.get("adjustment"),
            "cell_stock_volume_ml": calc.get("cell_stock_volume_ml"),
            "medium_to_add_ml": calc.get("medium_to_add_ml"),
            "supernatant_removed_ml": calc.get("supernatant_removed_ml"),
            "host_medium_total_ml": calc.get("host_medium_total_ml"),
            "plasmids": condition.get("plasmids") or [],
        }
        groups.append(
            {
                "label": condition.get("label") or condition.get("condition_id"),
                "inputs": inputs,
                "recipe": recipe,
            }
        )
    return groups


def _commit_plan_to_run(plan_id: int, payload: dict) -> dict:
    """把方案转成一条转染记录（TRANSFECT 动作 + 快照 + 可选的输出批次）。"""
    database = get_db()
    plan_row = database.get_transfection_plan(plan_id)
    if plan_row is None:
        raise ValueError(f"转染实验方案不存在：{plan_id}")
    if plan_row.get("run_id"):
        raise ValueError(
            f"方案已保存为转染记录 #{plan_row['run_id']}，不能重复保存"
        )
    if plan_row.get("measured_density") is None:
        raise ValueError("请先录入计数结果并重算，再保存为转染记录")
    computed = transfection_plan.compute_plan(plan_row)
    totals = computed.get("totals") or {}
    if int(totals.get("error_count") or 0) > 0:
        raise ValueError("方案中仍有配方错误，请先修正后再保存")
    if float(totals.get("stock_volume_shortfall_ml") or 0) > 0:
        raise ValueError("细胞悬液需求超过可用量，请先补足或调整条件")

    batch_id = str(payload.get("batch_id") or "").strip()
    if not batch_id:
        raise ValueError("缺少来源批次 batch_id")
    source = database.get_batch(batch_id)
    if source is None:
        raise ValueError(f"来源批次不存在：{batch_id}")
    date = _parse_date(payload.get("date") or plan_row.get("planned_at"))
    operator = str(payload.get("operator") or "").strip()
    note = str(payload.get("note") or "").strip()
    dna_lot = str(payload.get("dna_lot") or "").strip()
    pei_lot = str(payload.get("pei_lot") or "").strip()
    if len(dna_lot) > 80 or len(pei_lot) > 80:
        raise ValueError("试剂批号不能超过 80 个字符")
    create_output = _payload_bool(payload.get("create_output"), True)
    output_batch_id = None
    if create_output:
        if source.get("passage") is None:
            raise ValueError(
                "来源批次缺少代次，无法生成转染后批次；可关闭「转染后建立新批次」"
            )
        output_batch_id = database.generate_batch_id(
            source["cell_line"],
            source["passage"],
            on_date=date,
            culture_type="TX",
            operator=operator,
        )
    groups = _plan_run_groups(computed)
    if not groups:
        raise ValueError("方案没有可保存的条件")
    vessel_label = str(computed.get("name") or "转染方案")
    config_snapshot = {
        "source": "transfection_plan",
        "plan_id": plan_id,
        "plan_name": computed.get("name"),
        "planned_at": computed.get("planned_at"),
        "measured_density": computed.get("measured_density"),
        "measured_at": computed.get("measured_at"),
        "settings": computed.get("settings"),
    }
    record = database.record_transfection(
        batch_id=batch_id,
        output_batch_id=output_batch_id,
        vessel_label=vessel_label,
        performed_at=date,
        operator=operator,
        note=note,
        action_note=f"转染方案 {vessel_label}，{len(groups)} 组",
        dna_lot=dna_lot,
        pei_lot=pei_lot,
        config_snapshot=config_snapshot,
        groups=groups,
        plan_id=plan_id,
    )
    run = database.get_transfection_run(record["run_id"])
    run["batch"] = source
    if output_batch_id:
        run["output_batch"] = database.get_batch(output_batch_id)
    plan_after = database.get_transfection_plan(plan_id)
    return {
        "recorded": True,
        "run": run,
        "plan": (
            transfection_plan.compute_plan(plan_after) if plan_after else None
        ),
        **record,
    }


@app.get("/projects")
def project_list_page():
    database = get_db()
    return project_page.render_projects(
        database.list_projects(limit=200), home_url=_web_home_url()
    )


@app.get("/projects/new")
def project_new_page():
    return project_page.render_new(
        project.project_form_defaults(), home_url=_web_home_url()
    )


@app.post("/projects/new")
def project_create_page():
    form_payload = dict(request.form)
    try:
        form_payload["design_csv"] = _read_uploaded_csv(
            form_payload.get("design_csv", ""), field_name="design_file"
        )
        project_fields, groups = project.parse_project_form(form_payload)
        database = get_db()
        created = database.create_project(**project_fields, groups=groups)
        project_row = database.get_project(created["project_id"])
        group_rows = database.list_project_groups(created["project_id"])
        if project_fields.get("design_csv", "").strip() and group_rows:
            project.create_plan_for_group(database, project_row, group_rows[0])
        return redirect(
            url_for(
                "project_detail_page",
                project_id=created["project_id"],
                created=1,
            )
        )
    except ValueError as exc:
        return (
            project_page.render_new(
                form_payload, error=str(exc), home_url=_web_home_url()
            ),
            400,
        )


@app.get("/projects/<int:project_id>/edit")
def project_edit_page(project_id: int):
    database = get_db()
    project_row = database.get_project(project_id)
    if project_row is None:
        abort(404, description="项目不存在")
    if not database.project_is_editable(project_id):
        abort(400, description="项目已执行或已有过程数据，不能编辑")
    groups = database.list_project_groups(project_id)
    return project_page.render_edit(
        project.project_edit_form(project_row, groups),
        project_id,
        home_url=_web_home_url(),
    )


@app.post("/projects/<int:project_id>/edit")
def project_edit_save(project_id: int):
    database = get_db()
    if database.get_project(project_id) is None:
        abort(404, description="项目不存在")
    form_payload = dict(request.form)
    try:
        form_payload["design_csv"] = _read_uploaded_csv(
            form_payload.get("design_csv", ""), field_name="design_file"
        )
        project.edit_project(database, project_id, form_payload)
    except ValueError as exc:
        return (
            project_page.render_edit(
                form_payload,
                project_id,
                error=str(exc),
                home_url=_web_home_url(),
            ),
            400,
        )
    return redirect(
        url_for("project_detail_page", project_id=project_id, updated=1)
    )


@app.get("/counts")
def basic_count_list_page():
    database = get_db()
    return basic_count_page.render_list(
        database.list_basic_counts(limit=100),
        database.list_batches(limit=200),
        home_url=_web_home_url(),
    )


@app.post("/counts")
def basic_count_create_page():
    database = get_db()
    try:
        payload = basic_count_page.parse_count_form(request.form)
        if payload.get("batch_id"):
            batch = database.get_batch(payload["batch_id"])
            if batch is None:
                raise ValueError(f"批次不存在：{payload['batch_id']}")
            if not payload.get("cell_line"):
                payload["cell_line"] = str(batch.get("cell_line") or "")
        metrics = basic_count_page.compute_metrics(
            database, payload["raw_counts"], payload["measured_at"]
        )
        count = database.create_basic_count(**payload, **metrics)
    except ValueError as exc:
        return (
            basic_count_page.render_list(
                database.list_basic_counts(limit=100),
                database.list_batches(limit=200),
                error=str(exc),
                home_url=_web_home_url(),
            ),
            400,
        )
    return redirect(
        url_for("basic_count_detail_page", count_id=count["count_id"], saved=1)
    )


def _basic_count_targets(count: dict) -> list[dict]:
    return basic_count_page.build_targets(get_db(), count, _web_home_url())


@app.get("/counts/<int:count_id>")
def basic_count_detail_page(count_id: int):
    database = get_db()
    count = database.get_basic_count(count_id)
    if count is None:
        abort(404, description="基础计数不存在")
    message = None
    if request.args.get("imported") == "growth":
        message = "已导入生长实验测量"
    elif request.args.get("imported") == "process":
        message = "已导入转染过程测量"
    elif request.args.get("saved"):
        message = "基础计数已保存"
    return basic_count_page.render_detail(
        count,
        _basic_count_targets(count),
        message=message,
    )


@app.post("/counts/<int:count_id>/import-growth")
def basic_count_import_growth(count_id: int):
    database = get_db()
    count = database.get_basic_count(count_id)
    if count is None:
        abort(404, description="基础计数不存在")
    try:
        experiment_id = int(request.form.get("experiment_id"))
        arm_id = int(request.form.get("arm_id"))
        experiment = database.get_growth_experiment(experiment_id)
        if experiment is None:
            raise ValueError("生长实验不存在")
        arm = next(
            (
                item
                for item in database.list_growth_arms(experiment_id)
                if int(item["arm_id"]) == arm_id
            ),
            None,
        )
        if arm is None:
            raise ValueError("生长实验瓶不存在")
        on_date = _parse_date(request.form.get("measured_at"))
        measured_dt = dt.datetime.combine(on_date, dt.time(12, 0))
        started = _parse_datetime(experiment.get("started_at"), "实验开始时间")
        if measured_dt < started:
            raise ValueError("测量时间不能早于实验开始时间")
        rows = [
            {
                "arm_id": arm_id,
                "batch_id": arm["batch_id"],
                "counts": count["raw_counts"],
                "metrics": {
                    "n": len(count["raw_counts"]),
                    "avg": count["avg_density"],
                    "rd": count["rd"],
                    "cv": count["cv"],
                    "range": count["range_value"],
                },
                "verdict": count["verdict"],
                "message": count.get("check_details") or "",
                "note": f"基础计数 #{count_id}",
            }
        ]
        database.record_growth_measurements(
            experiment_id=experiment_id,
            measured_at=measured_dt.isoformat(timespec="seconds"),
            operator=count.get("operator") or "",
            note=f"基础计数 #{count_id}",
            rows=rows,
        )
    except ValueError as exc:
        return (
            basic_count_page.render_detail(
                count,
                _basic_count_targets(count),
                error=str(exc),
            ),
            400,
        )
    return redirect(
        url_for(
            "basic_count_detail_page",
            count_id=count_id,
            imported="growth",
        )
    )


@app.post("/counts/<int:count_id>/import-process")
def basic_count_import_process(count_id: int):
    database = get_db()
    count = database.get_basic_count(count_id)
    if count is None:
        abort(404, description="基础计数不存在")
    try:
        plan_id = int(request.form.get("plan_id"))
        plan = database.get_transfection_plan(plan_id)
        if plan is None:
            raise ValueError("转染方案不存在")
        condition_id = str(request.form.get("condition_id") or "").strip()
        condition = next(
            (
                item
                for item in plan.get("conditions") or []
                if str(item.get("condition_id") or "") == condition_id
            ),
            None,
        )
        if condition is None:
            raise ValueError("方案条件不存在")
        stage = str(request.form.get("stage") or "").strip()
        if stage not in transfection_process_page.PROCESS_STAGES:
            raise ValueError("过程阶段无效")
        on_date = _parse_date(request.form.get("measured_at"))
        database.add_transfection_process_measurement(
            plan_id,
            group_id=plan.get("group_id"),
            condition_id=condition_id,
            batch_id=str(condition.get("batch_id") or ""),
            stage=stage,
            measured_at=on_date.isoformat(),
            density=count["avg_density"],
            viability=count["viability"],
            diameter=count["diameter"],
            note=f"基础计数 #{count_id}",
            operator=count.get("operator") or "",
        )
    except ValueError as exc:
        return (
            basic_count_page.render_detail(
                count,
                _basic_count_targets(count),
                error=str(exc),
            ),
            400,
        )
    return redirect(
        url_for(
            "basic_count_detail_page",
            count_id=count_id,
            imported="process",
        )
    )


@app.get("/api/basic-counts/<int:count_id>")
@api_route
def api_basic_count_detail(count_id: int):
    count = get_db().get_basic_count(count_id)
    if count is None:
        return jsonify({"ok": False, "error": f"基础计数不存在：{count_id}"}), 404
    return jsonify({"ok": True, "count": count})


@app.get("/api/basic-counts")
@api_route
def api_basic_count_list():
    try:
        limit = int(request.args.get("limit", 100))
    except ValueError:
        raise ValueError("limit 必须是整数") from None
    counts = get_db().list_basic_counts(limit=max(1, min(limit, 200)))
    return jsonify({"ok": True, "count": len(counts), "counts": counts})


@app.post("/api/basic-counts")
@api_route
def api_basic_count_create():
    database = get_db()
    payload = _payload()
    if isinstance(payload.get("raw_counts"), (list, tuple)):
        payload = dict(payload)
        payload["raw_counts"] = " ".join(
            str(value) for value in payload["raw_counts"]
        )
    parsed = basic_count_page.parse_count_form(payload)
    if parsed.get("batch_id"):
        batch = database.get_batch(parsed["batch_id"])
        if batch is None:
            raise ValueError(f"批次不存在：{parsed['batch_id']}")
        if not parsed.get("cell_line"):
            parsed["cell_line"] = str(batch.get("cell_line") or "")
    metrics = basic_count_page.compute_metrics(
        database, parsed["raw_counts"], parsed["measured_at"]
    )
    count = database.create_basic_count(**parsed, **metrics)
    return jsonify({"ok": True, "count": count})


@app.get("/api/basic-counts/<int:count_id>/targets")
@api_route
def api_basic_count_targets(count_id: int):
    database = get_db()
    count = database.get_basic_count(count_id)
    if count is None:
        return jsonify({"ok": False, "error": f"基础计数不存在：{count_id}"}), 404
    return jsonify(
        {
            "ok": True,
            "count": count,
            "targets": basic_count_page.build_targets(
                database, count, _web_home_url()
            ),
        }
    )


@app.post("/api/basic-counts/<int:count_id>/import-growth")
@api_route
def api_basic_count_import_growth(count_id: int):
    database = get_db()
    count = database.get_basic_count(count_id)
    if count is None:
        return jsonify({"ok": False, "error": f"基础计数不存在：{count_id}"}), 404
    payload = _payload()
    try:
        experiment_id = int(payload.get("experiment_id"))
        arm_id = int(payload.get("arm_id"))
    except (TypeError, ValueError):
        raise ValueError("缺少有效的 experiment_id / arm_id") from None
    experiment = database.get_growth_experiment(experiment_id)
    if experiment is None:
        raise ValueError("生长实验不存在")
    arm = next(
        (
            item
            for item in database.list_growth_arms(experiment_id)
            if int(item["arm_id"]) == arm_id
        ),
        None,
    )
    if arm is None:
        raise ValueError("生长实验瓶不存在")
    on_date = _parse_date(payload.get("measured_at"))
    measured_dt = dt.datetime.combine(on_date, dt.time(12, 0))
    started = _parse_datetime(experiment.get("started_at"), "实验开始时间")
    if measured_dt < started:
        raise ValueError("测量时间不能早于实验开始时间")
    created = database.record_growth_measurements(
        experiment_id=experiment_id,
        measured_at=measured_dt.isoformat(timespec="seconds"),
        operator=count.get("operator") or "",
        note=f"基础计数 #{count_id}",
        rows=[
            {
                "arm_id": arm_id,
                "batch_id": arm["batch_id"],
                "counts": count["raw_counts"],
                "metrics": {
                    "n": len(count["raw_counts"]),
                    "avg": count["avg_density"],
                    "rd": count["rd"],
                    "cv": count["cv"],
                    "range": count["range_value"],
                },
                "verdict": count["verdict"],
                "message": count.get("check_details") or "",
                "note": f"基础计数 #{count_id}",
            }
        ],
    )
    return jsonify({"ok": True, "measurements": created})


@app.post("/api/basic-counts/<int:count_id>/import-process")
@api_route
def api_basic_count_import_process(count_id: int):
    database = get_db()
    count = database.get_basic_count(count_id)
    if count is None:
        return jsonify({"ok": False, "error": f"基础计数不存在：{count_id}"}), 404
    payload = _payload()
    try:
        plan_id = int(payload.get("plan_id"))
    except (TypeError, ValueError):
        raise ValueError("缺少有效的 plan_id") from None
    plan = database.get_transfection_plan(plan_id)
    if plan is None:
        raise ValueError("转染方案不存在")
    condition_id = str(payload.get("condition_id") or "").strip()
    condition = next(
        (
            item
            for item in plan.get("conditions") or []
            if str(item.get("condition_id") or "") == condition_id
        ),
        None,
    )
    if condition is None:
        raise ValueError("方案条件不存在")
    stage = str(payload.get("stage") or "").strip()
    if stage not in transfection_process_page.PROCESS_STAGES:
        raise ValueError("过程阶段无效")
    on_date = _parse_date(payload.get("measured_at"))
    measurement = database.add_transfection_process_measurement(
        plan_id,
        group_id=plan.get("group_id"),
        condition_id=condition_id,
        batch_id=str(condition.get("batch_id") or ""),
        stage=stage,
        measured_at=on_date.isoformat(),
        density=count["avg_density"],
        viability=count["viability"],
        diameter=count["diameter"],
        note=f"基础计数 #{count_id}",
        operator=count.get("operator") or "",
    )
    return jsonify({"ok": True, "measurement": measurement})


@app.get("/api/projects")
@api_route
def api_project_list():
    try:
        limit = int(request.args.get("limit", 200))
    except ValueError:
        raise ValueError("limit 必须是整数") from None
    projects = get_db().list_projects(limit=max(1, min(limit, 200)))
    return jsonify({"ok": True, "count": len(projects), "projects": projects})


@app.get("/api/projects/form-defaults")
@api_route
def api_project_form_defaults():
    form = project.project_form_defaults()
    form["plasmids"] = [
        {
            "name": form.get("plasmid_a_name") or "质粒A",
            "target": form.get("plasmid_a_target") or "",
            "dna_stock_ug_per_ul": form.get("dna_stock_a_ug_per_ul") or 1.0,
            "mass_ratio": form.get("dna_mass_ratio_a") or 1,
        },
        {
            "name": form.get("plasmid_b_name") or "质粒B",
            "target": form.get("plasmid_b_target") or "",
            "dna_stock_ug_per_ul": form.get("dna_stock_b_ug_per_ul") or 1.0,
            "mass_ratio": form.get("dna_mass_ratio_b") or 1,
        },
    ]
    return jsonify({"ok": True, "form": form})


@app.post("/api/projects")
@api_route
def api_project_create():
    database = get_db()
    payload = _payload()
    project_fields, groups = project.parse_project_form(payload)
    created = database.create_project(**project_fields, groups=groups)
    project_id = int(created["project_id"])
    project_row = database.get_project(project_id)
    group_rows = database.list_project_groups(project_id)
    if (
        str(project_fields.get("design_csv") or "").strip()
        and group_rows
        and project_row is not None
    ):
        project.create_plan_for_group(database, project_row, group_rows[0])
    return jsonify({"ok": True, "project_id": project_id})


@app.get("/api/projects/<int:project_id>")
@api_route
def api_project_detail(project_id: int):
    database = get_db()
    project_row = database.get_project(project_id)
    if project_row is None:
        return jsonify({"ok": False, "error": f"项目不存在：{project_id}"}), 404
    groups = database.list_project_groups(project_id)
    plans = database.list_transfection_plans(limit=200, project_id=project_id)
    try:
        design_rows = project.parse_design_csv(
            project_row.get("design_csv") or ""
        )
    except ValueError:
        design_rows = []
    return jsonify(
        {
            "ok": True,
            "project": project_row,
            "groups": groups,
            "plans": plans,
            "design_rows": design_rows,
            "editable": database.project_is_editable(project_id),
        }
    )


@app.get("/api/projects/<int:project_id>/edit-form")
@api_route
def api_project_edit_form(project_id: int):
    database = get_db()
    project_row = database.get_project(project_id)
    if project_row is None:
        return jsonify({"ok": False, "error": f"项目不存在：{project_id}"}), 404
    if not database.project_is_editable(project_id):
        raise ValueError("项目已执行或已有过程数据，不能编辑")
    form = project.project_edit_form(
        project_row, database.list_project_groups(project_id)
    )
    return jsonify({"ok": True, "form": form})


@app.patch("/api/projects/<int:project_id>")
@api_route
def api_project_update(project_id: int):
    database = get_db()
    if database.get_project(project_id) is None:
        return jsonify({"ok": False, "error": f"项目不存在：{project_id}"}), 404
    payload = _payload()
    project.edit_project(database, project_id, payload)
    return jsonify({"ok": True, "project_id": int(project_id)})


@app.post("/api/projects/<int:project_id>/groups/<int:group_id>/plan")
@api_route
def api_project_group_plan(project_id: int, group_id: int):
    database = get_db()
    project_row = database.get_project(project_id)
    group = database.get_project_group(group_id)
    if (
        project_row is None
        or group is None
        or int(group["project_id"]) != int(project_id)
    ):
        return jsonify({"ok": False, "error": "项目或实验组不存在"}), 404
    plan_id = project.create_plan_for_group(database, project_row, group)
    return jsonify({"ok": True, "plan_id": int(plan_id)})


@app.get("/projects/<int:project_id>")
def project_detail_page(project_id: int):
    database = get_db()
    project_row = database.get_project(project_id)
    if project_row is None:
        abort(404, description="项目不存在")
    groups = database.list_project_groups(project_id)
    plans = database.list_transfection_plans(limit=200, project_id=project_id)
    try:
        design_rows = project.parse_design_csv(project_row.get("design_csv") or "")
    except ValueError:
        design_rows = []
    message = None
    if request.args.get("created"):
        message = "项目已创建，第 1 组方案已生成"
    elif request.args.get("updated"):
        message = "项目已更新，未执行方案已重新生成"
    return project_page.render_detail(
        project_row,
        groups,
        plans,
        design_rows,
        message=message,
        home_url=_web_home_url(),
        editable=database.project_is_editable(project_id),
    )


@app.post("/projects/<int:project_id>/groups/<int:group_id>/plan")
def project_group_plan_page(project_id: int, group_id: int):
    database = get_db()
    project_row = database.get_project(project_id)
    group = database.get_project_group(group_id)
    if project_row is None or group is None or int(group["project_id"]) != int(project_id):
        abort(404, description="项目或实验组不存在")
    try:
        plan_id = project.create_plan_for_group(database, project_row, group)
    except ValueError as exc:
        groups = database.list_project_groups(project_id)
        plans = database.list_transfection_plans(limit=200, project_id=project_id)
        try:
            design_rows = project.parse_design_csv(project_row.get("design_csv") or "")
        except ValueError:
            design_rows = []
        return (
            project_page.render_detail(
                project_row,
                groups,
                plans,
                design_rows,
                error=str(exc),
                home_url=_web_home_url(),
            ),
            400,
        )
    return redirect(
        url_for("transfection_plan_detail_page", plan_id=plan_id, saved=1)
    )


@app.get("/transfection/plans")
def transfection_plan_list_page():
    database = get_db()
    try:
        defaults = _plan_defaults(dt.date.today())
    except ValueError:
        defaults = dict(transfection_plan.PLAN_DEFAULT_SETTINGS)
    return transfection_plan_page.render_list(
        database.list_transfection_plans(limit=200),
        defaults,
        home_url=_web_home_url(),
    )


@app.post("/transfection/plans/import")
def transfection_plan_import_page():
    form_payload = {key: request.form.get(key, "") for key in PLAN_FORM_FIELDS}
    try:
        form_payload["csv_text"] = _read_uploaded_csv(
            form_payload.get("csv_text", "")
        )
        defaults = _plan_defaults(form_payload.get("planned_at") or None)
        plan = transfection_plan.build_plan(form_payload, defaults)
        database = get_db()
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
        return redirect(
            url_for(
                "transfection_plan_detail_page",
                plan_id=result["plan_id"],
                saved=1,
            )
        )
    except ValueError as exc:
        database = get_db()
        try:
            defaults = _plan_defaults(form_payload.get("planned_at") or None)
        except ValueError:
            defaults = dict(transfection_plan.PLAN_DEFAULT_SETTINGS)
        return (
            transfection_plan_page.render_list(
                database.list_transfection_plans(limit=200),
                defaults,
                error=str(exc),
                form=form_payload,
                home_url=_web_home_url(),
            ),
            400,
        )


@app.get("/transfection/plans/<int:plan_id>")
def transfection_plan_detail_page(plan_id: int):
    plan = _get_computed_plan(plan_id)
    if plan is None:
        abort(404, description="转染实验方案不存在")
    message = None
    if request.args.get("saved"):
        message = "方案已创建"
    elif request.args.get("updated"):
        message = "已更新计数并重算"
    elif request.args.get("reimported"):
        message = "已替换条件并重算"
    elif request.args.get("recorded"):
        message = f'已保存为转染记录 #{plan.get("run_id")}'
    batches = get_db().list_batches(limit=200)
    density_groups = []
    if plan.get("measured_density") is not None:
        density_groups = density_adjust.sync_work(get_db(), plan)
    return transfection_plan_page.render_detail(
        plan,
        message=message,
        batches=batches,
        density_groups=density_groups,
    )


@app.get("/transfection/plans/<int:plan_id>/process")
def transfection_plan_process_page(plan_id: int):
    plan = _get_computed_plan(plan_id)
    if plan is None:
        abort(404, description="转染实验方案不存在")
    process_rows = get_db().list_transfection_process(plan_id)
    measurement_count = get_db().count_transfection_process_measurements(plan_id)
    message = "过程读数已保存" if request.args.get("saved") else None
    return transfection_process_page.render(
        plan,
        process_rows,
        message=message,
        measurement_count=measurement_count,
    )


@app.post("/transfection/plans/<int:plan_id>/process")
def transfection_plan_process_save(plan_id: int):
    plan = _get_computed_plan(plan_id)
    if plan is None:
        abort(404, description="转染实验方案不存在")
    database = get_db()
    try:
        rows = transfection_process_page.parse_process_form(
            request.form, plan.get("conditions") or []
        )
        database.upsert_transfection_process_rows(
            plan_id, plan.get("group_id"), rows
        )
    except ValueError as exc:
        return (
            transfection_process_page.render(
                plan,
                database.list_transfection_process(plan_id),
                error=str(exc),
                measurement_count=database.count_transfection_process_measurements(
                    plan_id
                ),
            ),
            400,
        )
    return redirect(
        url_for("transfection_plan_process_page", plan_id=plan_id, saved=1)
    )


@app.get("/transfection/plans/<int:plan_id>/measurements")
def transfection_plan_measurements_page(plan_id: int):
    plan = _get_computed_plan(plan_id)
    if plan is None:
        abort(404, description="转染实验方案不存在")
    measurements = get_db().list_transfection_process_measurements(plan_id)
    message = None
    if request.args.get("saved"):
        message = "测量已保存"
    elif request.args.get("deleted"):
        message = "测量已删除"
    return transfection_process_page.render_measurements(
        plan, measurements, message=message
    )


@app.post("/transfection/plans/<int:plan_id>/measurements")
def transfection_plan_measurements_save(plan_id: int):
    plan = _get_computed_plan(plan_id)
    if plan is None:
        abort(404, description="转染实验方案不存在")
    database = get_db()
    if request.form.get("delete_measurement"):
        try:
            measurement_id = int(request.form.get("delete_measurement"))
        except ValueError:
            measurement_id = -1
        database.delete_transfection_process_measurement(plan_id, measurement_id)
        return redirect(
            url_for("transfection_plan_measurements_page", plan_id=plan_id, deleted=1)
        )
    try:
        payload = transfection_process_page.parse_measurement_form(
            request.form, plan.get("conditions") or []
        )
        database.add_transfection_process_measurement(
            plan_id,
            group_id=plan.get("group_id"),
            **payload,
        )
    except ValueError as exc:
        return (
            transfection_process_page.render_measurements(
                plan,
                database.list_transfection_process_measurements(plan_id),
                error=str(exc),
                form=request.form,
            ),
            400,
        )
    return redirect(
        url_for("transfection_plan_measurements_page", plan_id=plan_id, saved=1)
    )


@app.post("/transfection/plans/<int:plan_id>/update")
def transfection_plan_update_page(plan_id: int):
    database = get_db()
    plan_row = database.get_transfection_plan(plan_id)
    if plan_row is None:
        abort(404, description="转染实验方案不存在")
    if plan_row.get("run_id"):
        return (
            transfection_plan_page.render_detail(
                transfection_plan.compute_plan(plan_row),
                error="方案已保存为转染记录，不能再修改",
                batches=database.list_batches(limit=200),
            ),
            400,
        )
    payload = {
        key: request.form.get(key, "")
        for key in ("measured_density", "measured_at", "stock_volume_ml", "note")
        if key in request.form
    }
    try:
        fields = transfection_plan.normalize_plan_update(payload)
        database.update_transfection_plan(plan_id, fields)
        if "measured_density" in fields:
            database.reset_density_work(plan_id)
    except ValueError as exc:
        return (
            transfection_plan_page.render_detail(
                transfection_plan.compute_plan(plan_row),
                error=str(exc),
                batches=database.list_batches(limit=200),
            ),
            400,
        )
    return redirect(
        url_for("transfection_plan_detail_page", plan_id=plan_id, updated=1)
    )


def _density_group(database, plan, target):
    groups = density_adjust.sync_work(database, plan)
    for group in groups:
        if abs(float(group["target_density"]) - float(target)) < 1e-12:
            return group
    return None


@app.get("/transfection/plans/<int:plan_id>/density")
def transfection_density_page(plan_id: int):
    database = get_db()
    plan = _get_computed_plan(plan_id)
    if plan is None:
        abort(404, description="转染实验方案不存在")
    groups = []
    if plan.get("measured_density") is not None:
        groups = density_adjust.sync_work(database, plan)
    message = None
    if request.args.get("confirmed"):
        message = "已记录密度调整操作，请复测后填写结果"
    elif request.args.get("recounted"):
        message = "复测密度已保存"
    return density_adjust_page.render(
        plan,
        groups,
        database.list_density_adjustment_logs(plan_id),
        message=message,
    )


@app.post("/transfection/plans/<int:plan_id>/density/confirm")
def transfection_density_confirm(plan_id: int):
    database = get_db()
    plan = _get_computed_plan(plan_id)
    if plan is None:
        abort(404, description="转染实验方案不存在")
    try:
        target = float(request.form.get("target_density"))
        group = _density_group(database, plan, target)
        if group is None:
            raise ValueError("目标密度不存在")
        if group.get("action") not in ("dilute", "concentrate"):
            raise ValueError("当前目标密度不需要确认操作")
        database.add_density_adjustment_log(
            plan_id,
            target_density=target,
            from_density=group.get("current_density"),
            action=group["action"],
            stock_volume_ml=group.get("stock_volume_ml"),
            medium_volume_ml=group.get("medium_volume_ml"),
            supernatant_removed_ml=group.get("supernatant_removed_ml"),
            operator=str(request.form.get("operator") or plan.get("operator") or ""),
            note=str(request.form.get("note") or ""),
        )
        database.upsert_density_work(
            plan_id,
            target_density=target,
            current_density=float(group["current_density"]),
            tolerance=float(group["tolerance"]),
            status="AWAITING_RECOUNT",
        )
    except (TypeError, ValueError) as exc:
        return (
            density_adjust_page.render(
                plan,
                density_adjust.sync_work(database, plan),
                database.list_density_adjustment_logs(plan_id),
                error=str(exc),
            ),
            400,
        )
    return redirect(
        url_for("transfection_density_page", plan_id=plan_id, confirmed=1)
    )


@app.post("/transfection/plans/<int:plan_id>/density/recount")
def transfection_density_recount(plan_id: int):
    database = get_db()
    plan = _get_computed_plan(plan_id)
    if plan is None:
        abort(404, description="转染实验方案不存在")
    try:
        target = float(request.form.get("target_density"))
        result = float(request.form.get("result_density"))
        if result <= 0:
            raise ValueError("复测密度必须大于 0")
        group = _density_group(database, plan, target)
        if group is None:
            raise ValueError("目标密度不存在")
        database.add_density_adjustment_log(
            plan_id,
            target_density=target,
            from_density=group.get("current_density"),
            action="recount",
            result_density=result,
            operator=str(request.form.get("operator") or plan.get("operator") or ""),
            note=str(request.form.get("note") or ""),
        )
        updated = density_adjust.operation(
            target,
            result,
            float(group["working_volume_ml"]),
            float(group["tolerance"]),
        )
        database.upsert_density_work(
            plan_id,
            target_density=target,
            current_density=result,
            tolerance=float(group["tolerance"]),
            status=updated["status"],
        )
    except (TypeError, ValueError) as exc:
        return (
            density_adjust_page.render(
                plan,
                density_adjust.sync_work(database, plan),
                database.list_density_adjustment_logs(plan_id),
                error=str(exc),
            ),
            400,
        )
    return redirect(
        url_for("transfection_density_page", plan_id=plan_id, recounted=1)
    )


@app.post("/transfection/plans/<int:plan_id>/import")
def transfection_plan_reimport_page(plan_id: int):
    database = get_db()
    plan_row = database.get_transfection_plan(plan_id)
    if plan_row is None:
        abort(404, description="转染实验方案不存在")
    if plan_row.get("run_id"):
        return (
            transfection_plan_page.render_detail(
                transfection_plan.compute_plan(plan_row),
                error="方案已保存为转染记录，不能再修改",
                batches=database.list_batches(limit=200),
            ),
            400,
        )
    try:
        csv_text = _read_uploaded_csv(request.form.get("csv_text", ""))
        conditions = transfection_plan.parse_conditions_csv(
            csv_text, plan_row["settings"], plan_row.get("cell_line") or ""
        )
        database.update_transfection_plan(plan_id, {"conditions": conditions})
    except ValueError as exc:
        return (
            transfection_plan_page.render_detail(
                transfection_plan.compute_plan(plan_row),
                error=str(exc),
                batches=database.list_batches(limit=200),
            ),
            400,
        )
    return redirect(
        url_for(
            "transfection_plan_detail_page", plan_id=plan_id, reimported=1
        )
    )


@app.get("/transfection/plans/<int:plan_id>/sheet")
def transfection_plan_sheet_page(plan_id: int):
    plan = _get_computed_plan(plan_id)
    if plan is None:
        abort(404, description="转染实验方案不存在")
    return transfection_plan_page.render_sheet(plan)


@app.post("/transfection/plans/<int:plan_id>/run")
def transfection_plan_run_page(plan_id: int):
    database = get_db()
    plan_row = database.get_transfection_plan(plan_id)
    if plan_row is None:
        abort(404, description="转染实验方案不存在")
    payload = {
        key: request.form.get(key, "")
        for key in (
            "batch_id",
            "date",
            "operator",
            "note",
            "dna_lot",
            "pei_lot",
            "create_output",
        )
    }
    try:
        _commit_plan_to_run(plan_id, payload)
    except ValueError as exc:
        plan = _get_computed_plan(plan_id)
        return (
            transfection_plan_page.render_detail(
                plan,
                error=str(exc),
                batches=database.list_batches(limit=200),
            ),
            400,
        )
    return redirect(
        url_for(
            "transfection_plan_detail_page", plan_id=plan_id, recorded=1
        )
    )


@app.get("/api/transfection/plans")
@api_route
def list_transfection_plans():
    try:
        limit = int(request.args.get("limit", 50))
    except ValueError:
        raise ValueError("limit 必须是整数") from None
    plans = get_db().list_transfection_plans(limit=max(1, min(limit, 200)))
    return jsonify({"ok": True, "count": len(plans), "plans": plans})


@app.get("/api/transfection/plans/import-template.csv")
def transfection_plan_template():
    data = transfection_plan.template_csv().encode("utf-8-sig")
    return send_file(
        io.BytesIO(data),
        mimetype="text/csv; charset=utf-8",
        as_attachment=True,
        download_name="transfection-plan-template.csv",
        max_age=0,
    )


@app.post("/api/transfection/plans")
@api_route
def create_transfection_plan():
    payload = _payload()
    defaults = _plan_defaults(payload.get("planned_at") or payload.get("date"))
    plan = transfection_plan.build_plan(payload, defaults)
    database = get_db()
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
    computed = database.get_transfection_plan(result["plan_id"])
    return jsonify(
        {
            "ok": True,
            "plan_id": result["plan_id"],
            "plan": transfection_plan.compute_plan(computed) if computed else None,
        }
    )


@app.get("/api/transfection/plans/<int:plan_id>")
@api_route
def get_transfection_plan(plan_id: int):
    plan = _get_computed_plan(plan_id)
    if plan is None:
        return jsonify({"ok": False, "error": f"转染实验方案不存在：{plan_id}"}), 404
    return jsonify({"ok": True, "plan": plan})


@app.patch("/api/transfection/plans/<int:plan_id>")
@api_route
def update_transfection_plan(plan_id: int):
    payload = _payload()
    database = get_db()
    plan_row = database.get_transfection_plan(plan_id)
    if plan_row is None:
        return jsonify({"ok": False, "error": f"转染实验方案不存在：{plan_id}"}), 404
    if plan_row.get("run_id"):
        raise ValueError("方案已保存为转染记录，不能再修改")
    fields = transfection_plan.normalize_plan_update(payload)
    csv_text = str(payload.get("csv_text") or "")
    if csv_text.strip():
        fields["conditions"] = transfection_plan.parse_conditions_csv(
            csv_text, plan_row["settings"], plan_row.get("cell_line") or ""
        )
    if not fields:
        raise ValueError("没有可更新的字段")
    updated = database.update_transfection_plan(plan_id, fields)
    if "measured_density" in fields or "conditions" in fields:
        database.reset_density_work(plan_id)
    if updated is None:
        return jsonify({"ok": False, "error": f"转染实验方案不存在：{plan_id}"}), 404
    return jsonify({"ok": True, "plan": transfection_plan.compute_plan(updated)})


@app.get("/api/transfection/plans/<int:plan_id>/density")
@api_route
def api_plan_density(plan_id: int):
    plan = _get_computed_plan(plan_id)
    if plan is None:
        return jsonify({"ok": False, "error": f"转染实验方案不存在：{plan_id}"}), 404
    database = get_db()
    groups = []
    if plan.get("measured_density") is not None:
        groups = density_adjust.sync_work(database, plan)
    for group in groups:
        group["description"] = density_adjust.describe(group)
    return jsonify(
        {
            "ok": True,
            "plan": plan,
            "groups": groups,
            "logs": database.list_density_adjustment_logs(plan_id),
        }
    )


@app.post("/api/transfection/plans/<int:plan_id>/density/confirm")
@api_route
def api_plan_density_confirm(plan_id: int):
    plan = _get_computed_plan(plan_id)
    if plan is None:
        return jsonify({"ok": False, "error": f"转染实验方案不存在：{plan_id}"}), 404
    payload = _payload()
    database = get_db()
    try:
        target = float(payload.get("target_density"))
        group = _density_group(database, plan, target)
        if group is None:
            raise ValueError("目标密度不存在")
        if group.get("action") not in ("dilute", "concentrate"):
            raise ValueError("当前目标密度不需要确认操作")
        database.add_density_adjustment_log(
            plan_id,
            target_density=target,
            from_density=group.get("current_density"),
            action=group["action"],
            stock_volume_ml=group.get("stock_volume_ml"),
            medium_volume_ml=group.get("medium_volume_ml"),
            supernatant_removed_ml=group.get("supernatant_removed_ml"),
            operator=str(payload.get("operator") or plan.get("operator") or ""),
            note=str(payload.get("note") or ""),
        )
        database.upsert_density_work(
            plan_id,
            target_density=target,
            current_density=float(group["current_density"]),
            tolerance=float(group["tolerance"]),
            status="AWAITING_RECOUNT",
        )
    except (TypeError, ValueError) as exc:
        raise ValueError(str(exc)) from None
    return jsonify({"ok": True, "target_density": target})


@app.post("/api/transfection/plans/<int:plan_id>/density/recount")
@api_route
def api_plan_density_recount(plan_id: int):
    plan = _get_computed_plan(plan_id)
    if plan is None:
        return jsonify({"ok": False, "error": f"转染实验方案不存在：{plan_id}"}), 404
    payload = _payload()
    database = get_db()
    try:
        target = float(payload.get("target_density"))
        result = float(payload.get("result_density"))
        if result <= 0:
            raise ValueError("复测密度必须大于 0")
        group = _density_group(database, plan, target)
        if group is None:
            raise ValueError("目标密度不存在")
        database.add_density_adjustment_log(
            plan_id,
            target_density=target,
            from_density=group.get("current_density"),
            action="recount",
            result_density=result,
            operator=str(payload.get("operator") or plan.get("operator") or ""),
            note=str(payload.get("note") or ""),
        )
        updated = density_adjust.operation(
            target,
            result,
            float(group["working_volume_ml"]),
            float(group["tolerance"]),
        )
        database.upsert_density_work(
            plan_id,
            target_density=target,
            current_density=result,
            tolerance=float(group["tolerance"]),
            status=updated["status"],
        )
    except (TypeError, ValueError) as exc:
        raise ValueError(str(exc)) from None
    return jsonify({"ok": True, "target_density": target, "result_density": result})


@app.get("/api/transfection/plans/<int:plan_id>/process")
@api_route
def api_plan_process(plan_id: int):
    plan = _get_computed_plan(plan_id)
    if plan is None:
        return jsonify({"ok": False, "error": f"转染实验方案不存在：{plan_id}"}), 404
    database = get_db()
    return jsonify(
        {
            "ok": True,
            "plan": plan,
            "process_rows": database.list_transfection_process(plan_id),
            "measurements": database.list_transfection_process_measurements(
                plan_id
            ),
            "measurement_count": database.count_transfection_process_measurements(
                plan_id
            ),
            "stages": list(transfection_process_page.PROCESS_STAGES),
            "stage_labels": dict(
                transfection_process_page.PROCESS_STAGE_LABELS
            ),
        }
    )


@app.post("/api/transfection/plans/<int:plan_id>/process")
@api_route
def api_plan_process_save(plan_id: int):
    plan = _get_computed_plan(plan_id)
    if plan is None:
        return jsonify({"ok": False, "error": f"转染实验方案不存在：{plan_id}"}), 404
    payload = _payload()
    condition_id = str(payload.get("condition_id") or "").strip()
    condition = next(
        (
            item
            for item in plan.get("conditions") or []
            if str(item.get("condition_id") or "") == condition_id
        ),
        None,
    )
    if condition is None:
        raise ValueError("方案条件不存在")
    form = {
        f"{field}__{condition_id}": payload.get(field, "")
        for field in (
            transfection_process_page.PROCESS_NUMERIC_FIELDS
            + transfection_process_page.PROCESS_TEXT_FIELDS
        )
    }
    rows = transfection_process_page.parse_process_form(form, [condition])
    get_db().upsert_transfection_process_rows(
        plan_id, plan.get("group_id"), rows
    )
    return jsonify({"ok": True, "rows": rows})


@app.post("/api/transfection/plans/<int:plan_id>/measurements")
@api_route
def api_plan_measurement_add(plan_id: int):
    plan = _get_computed_plan(plan_id)
    if plan is None:
        return jsonify({"ok": False, "error": f"转染实验方案不存在：{plan_id}"}), 404
    payload = _payload()
    parsed = transfection_process_page.parse_measurement_form(
        payload, plan.get("conditions") or []
    )
    measurement = get_db().add_transfection_process_measurement(
        plan_id,
        group_id=plan.get("group_id"),
        **parsed,
    )
    return jsonify({"ok": True, "measurement": measurement})


@app.delete("/api/transfection/plans/<int:plan_id>/measurements/<int:measurement_id>")
@api_route
def api_plan_measurement_delete(plan_id: int, measurement_id: int):
    if _get_computed_plan(plan_id) is None:
        return jsonify({"ok": False, "error": f"转染实验方案不存在：{plan_id}"}), 404
    get_db().delete_transfection_process_measurement(
        plan_id, measurement_id
    )
    return jsonify({"ok": True})


@app.post("/api/transfection/plans/<int:plan_id>/run")
@api_route
def commit_transfection_plan(plan_id: int):
    """把方案保存为转染记录（需要已录入计数结果）。"""
    database = get_db()
    if database.get_transfection_plan(plan_id) is None:
        return jsonify({"ok": False, "error": f"转染实验方案不存在：{plan_id}"}), 404
    result = _commit_plan_to_run(plan_id, _payload())
    return jsonify({"ok": True, **result})


@app.get("/api/transfection/plans/<int:plan_id>/export.csv")
@api_route
def export_transfection_plan_csv(plan_id: int):
    plan = _get_computed_plan(plan_id)
    if plan is None:
        return jsonify({"ok": False, "error": f"转染实验方案不存在：{plan_id}"}), 404
    data = transfection_plan_export.csv_bytes(plan)
    return send_file(
        io.BytesIO(data),
        mimetype="text/csv; charset=utf-8",
        as_attachment=True,
        download_name=f"transfection-plan-{plan_id}.csv",
        max_age=0,
    )


@app.get("/api/transfection/plans/<int:plan_id>/export.xlsx")
@api_route
def export_transfection_plan_xlsx(plan_id: int):
    plan = _get_computed_plan(plan_id)
    if plan is None:
        return jsonify({"ok": False, "error": f"转染实验方案不存在：{plan_id}"}), 404
    plan["process"] = get_db().list_transfection_process(plan_id)
    data = transfection_plan_export.xlsx_bytes(plan)
    return send_file(
        io.BytesIO(data),
        mimetype=(
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        ),
        as_attachment=True,
        download_name=f"transfection-plan-{plan_id}.xlsx",
        max_age=0,
    )


# --------------------------------------------------------------------------
# 数据复核：未通过尝试的临时会话
# --------------------------------------------------------------------------

@app.get("/api/pending")
@api_route
def list_pending():
    """列出 /tmp 里最近的未通过尝试；不写库。"""
    sessions = pending_module.list_sessions()
    return jsonify(
        {
            "ok": True,
            "sessions": sessions,
            "min_attempts": pending_module.MIN_ATTEMPTS,
            "max_attempts": pending_module.MAX_ATTEMPTS,
        }
    )


@app.post("/api/pending/analyze")
@api_route
def analyze_pending():
    """合并同一会话里的全部尝试并给出双判据结论（只算不写）。"""
    payload = _payload()
    session_key = str(payload.get("session_key") or "").strip()
    if not session_key:
        raise ValueError("缺少 session_key")
    session, _payload_for_attempt, data, review = _review_for_session(session_key)
    response = _recipe_to_response(data)
    response.update(
        {
            "session_key": session_key,
            "attempt_count": len(session.get("attempts") or []),
            "statistical_review": _public_review(
                review, len(session.get("attempts") or [])
            ),
            "can_record": review["level"] != "error",
        }
    )
    return jsonify(response)


# --------------------------------------------------------------------------
# 传代
# --------------------------------------------------------------------------

@app.post("/api/passage/calc")
@api_route
def passage_calc():
    """只算不记，用于客户端"先看结果再决定"的交互。"""
    payload = _payload()
    data = _compute_bottles(payload) if payload.get("bottles") else _compute(payload)
    return jsonify(_recipe_to_response(data))


@app.post("/api/passage")
@api_route
def create_passage():
    """计算 → 生成标签 → 一个事务写入批次 / 动作 / 计数记录。"""
    request_payload = _payload()
    review_key = str(request_payload.get("review_session_key") or "").strip()
    review = None
    review_data = None
    if review_key:
        session, review_payload, review_data, review_stats = _review_for_session(review_key)
        if review_stats["level"] == "error":
            raise ValueError(
                "统计复核仍不可用：合并均值的 95% 置信区间和 RD/CV 都未通过"
            )
        payload = review_payload
        review = {
            "session_key": review_key,
            "attempts": list(session.get("attempts") or []),
            "attempt_count": len(session.get("attempts") or []),
            "stats": review_stats,
        }
    else:
        payload = request_payload

    if payload.get("bottles"):
        data = review_data if review_data is not None else _compute_bottles(payload)
        return _create_multi_passage(payload, data, review)

    data = review_data if review_data is not None else _compute(payload)
    response = _recipe_to_response(data)
    recipe = data["recipe"]

    if not recipe["feasible"]:
        response.update({"recorded": False, "batch_id": None, "action_id": None, "label": None})
        return jsonify(response)

    cell_line = str(payload.get("cell_line") or "").strip()
    if not cell_line:
        raise ValueError("缺少细胞系名称 cell_line")
    culture_type = str(payload.get("culture_type") or "").strip()
    try:
        passage = int(payload.get("passage"))
    except (TypeError, ValueError):
        raise ValueError("传代代次 passage 必须是整数") from None
    if passage < 0:
        raise ValueError("传代代次 passage 不能为负数")

    close_parent = bool(payload.get("close_parent"))
    operator = str(payload.get("operator") or "").strip()
    note = str(payload.get("note") or "").strip()
    parent_batch_id = str(payload.get("parent_batch_id") or "").strip() or None
    on_date = _parse_date(payload.get("date"))
    database = get_db()
    force = bool(payload.get("force"))

    if parent_batch_id and not database.batch_exists(parent_batch_id):
        raise ValueError(f"父批次不存在：{parent_batch_id}")

    parent_batch = database.get_batch(parent_batch_id) if parent_batch_id else None
    if parent_batch:
        parent_cell_line = str(parent_batch.get("cell_line") or "")
        if parent_cell_line and parent_cell_line != cell_line:
            response["warnings"].append(
                f"细胞系与父批次不一致：父批次为 {parent_cell_line}，本次为 {cell_line}"
            )
        parent_passage = parent_batch.get("passage")
        if parent_passage is not None and passage != int(parent_passage) + 1:
            response["warnings"].append(
                f"代次不连续：父批次 P{parent_passage}，本次 P{passage}"
                f"（按惯例应为 P{int(parent_passage) + 1}）"
            )

    level = data["reliability"]["level"]
    session_key = pending_module.session_key(
        parent_batch_id,
        data["date"],
        cell_line=cell_line,
        passage=passage,
    )

    # Warning / Error 先暂存到 /tmp，不生成标签、不写正式库。
    # 同一父批次 + 同一计数日期的尝试，累计到次数后可在「数据复核」里合并。
    if review is None and level != "normal" and not force:
        attempt = _pending_attempt(
            payload,
            data,
            cell_line=cell_line,
            passage=passage,
            parent_batch_id=parent_batch_id,
            operator=operator,
            note=note,
            close_parent=close_parent,
        )
        pending = pending_module.add(
            session_key,
            batch_id=parent_batch_id or "",
            count_date=data["date"],
            cell_line=cell_line,
            passage=passage,
            attempt=attempt,
        )
        response.update(
            {
                "recorded": False,
                "batch_id": None,
                "action_id": None,
                "label": None,
                "pending": pending,
                "hint": (
                    "已暂存为待复核尝试；累计 "
                    f"{pending_module.MIN_ATTEMPTS} 次后可在「数据复核」里跨实验统计。"
                    "如确认数据可用，也可在请求中加入 force=true 强制记录"
                ),
            }
        )
        return jsonify(response)

    if review is not None:
        response["statistical_review"] = _public_review(
            review["stats"], review["attempt_count"]
        )
        response["review_session_key"] = review["session_key"]

    explicit_batch_id = str(payload.get("batch_id") or "").strip()
    if explicit_batch_id:
        if database.batch_exists(explicit_batch_id):
            raise ValueError(f"批次号已存在：{explicit_batch_id}")
        batch_id = explicit_batch_id
    else:
        batch_id = database.generate_batch_id(
            cell_line,
            passage,
            on_date,
            culture_type=culture_type,
            operator=operator,
        )

    label_fields = {
        "cell_line": cell_line,
        "passage": passage,
        "batch_id": batch_id,
        "mix_type": recipe["mix_type"],
        "volume": _round(recipe["v2"], 1),
        "additive": recipe["additive"],
    }
    label_path = functions.create_label(label_fields, settings_module.get_settings().label)

    if review is not None:
        verdict = "STATISTICAL_REVIEW"
        details = (
            f"统计复核({review['stats']['level']})："
            f"{review['attempt_count']} 次未通过尝试合并"
        )
    elif level == "normal":
        verdict = "OK"
        details = data["reliability"]["message"]
    elif force:
        verdict = "FORCED"
        details = data["reliability"]["message"]
    else:
        verdict = "OK"
        details = data["reliability"]["message"]

    params = {
        "target_volume_ml": recipe["v2"],
        "c2": recipe["c2"],
        "forced": (level != "normal") and force and review is None,
    }
    if review is not None:
        params["statistical_review"] = {
            "session_key": review["session_key"],
            "attempt_count": review["attempt_count"],
            "attempts": review["attempts"],
            "result": _public_review(review["stats"], review["attempt_count"]),
        }

    try:
        action_id = database.record_passage(
            batch_id=batch_id,
            cell_line=cell_line,
            passage=passage,
            on_date=on_date,
            operator=operator,
            note=note,
            parent_batch_id=parent_batch_id,
            close_parent=close_parent,
            counts=data["counts"],
            metrics=data["reliability"]["metrics"],
            verdict=verdict,
            details=details,
            c2=recipe["c2"],
            v2=recipe["v2"],
            v1=recipe["v1"],
            medium=recipe["medium"],
            label_path=label_path,
            label_fields=label_fields,
            params=params,
        )
    except Exception:
        # 写库失败时把刚生成的图片删掉，避免留下孤儿文件
        Path(label_path).unlink(missing_ok=True)
        raise

    if review is not None:
        # 原始尝试已经写进 action.params_json，临时文件可以清理
        pending_module.clear(review["session_key"])
    elif force and level != "normal":
        # 用户选择强制记录，避免这条尝试以后又被算进复核
        pending_module.remove_attempt(session_key, raw_counts=data["counts"])

    filename = Path(label_path).name
    response.update(
        {
            "recorded": True,
            "batch_id": batch_id,
            "action_id": action_id,
            "parent_batch_id": parent_batch_id,
            "label": {
                "filename": filename,
                "fields": label_fields,
                "lines": functions.label_lines(label_fields),
                "url": f"/api/label/{filename}",
                "download_url": f"/api/label/{filename}?download=1",
                "preview_url": f"/api/preview/{filename}",
            },
        }
    )
    return jsonify(response)


# --------------------------------------------------------------------------
# 生长实验
# --------------------------------------------------------------------------

def _parse_datetime(value, label: str) -> dt.datetime:
    if value in (None, ""):
        raise ValueError(f"缺少{label}")
    try:
        return dt.datetime.fromisoformat(str(value).strip())
    except ValueError:
        raise ValueError(f"{label} 格式应为 ISO 时间（如 2026-12-19T09:00:00）") from None


def _bool_arg(name: str, default: bool = True) -> bool:
    raw = request.args.get(name)
    if raw is None:
        return default
    return str(raw).strip().lower() not in ("0", "false", "no", "off")


def _growth_series(
    experiment: dict,
    arms: list[dict],
    measurements: list[dict],
    *,
    include_warning: bool = True,
    include_error: bool = True,
) -> dict:
    started = _parse_datetime(experiment.get("started_at"), "实验开始时间")
    points = []
    for item in measurements:
        verdict = str(item.get("verdict") or "").upper()
        if verdict == "ERROR" and not include_error:
            continue
        if verdict == "WARNING" and not include_warning:
            continue
        measured = _parse_datetime(item.get("measured_at"), "测量时间")
        elapsed_hours = (measured - started).total_seconds() / 3600.0
        points.append(
            {
                "measurement_id": item.get("measurement_id"),
                "arm_id": item.get("arm_id"),
                "batch_id": item.get("batch_id"),
                "condition": item.get("condition"),
                "measured_at": item.get("measured_at"),
                "elapsed_hours": _round(elapsed_hours, 4),
                "elapsed_days": _round(elapsed_hours / 24.0, 4),
                "avg_density": _round(item.get("avg_density"), 6),
                "rd": _round(item.get("rd"), 6),
                "cv": _round(item.get("cv"), 6),
                "n": item.get("n"),
                "verdict": verdict,
                "raw_counts": item.get("raw_counts") or [],
                "note": item.get("note") or "",
                "operator": item.get("operator") or "",
            }
        )
    return {
        "experiment": experiment,
        "started_at": experiment.get("started_at"),
        "arms": arms,
        "points": points,
    }


@app.get("/api/growth/experiments")
@api_route
def list_growth_experiments():
    experiments = get_db().list_growth_experiments()
    return jsonify(
        {
            "ok": True,
            "count": len(experiments),
            "experiments": experiments,
            "plot_available": growth_plot.PLOT_AVAILABLE,
        }
    )


@app.post("/api/growth/experiments")
@api_route
def create_growth_experiment():
    payload = _payload()
    name = str(payload.get("name") or "").strip()
    cell_line = str(payload.get("cell_line") or "").strip()
    if not name:
        raise ValueError("缺少实验名称 name")
    if not cell_line:
        raise ValueError("缺少细胞系名称 cell_line")
    started = _parse_datetime(payload.get("started_at"), "开始时间 started_at")
    planned = payload.get("planned_days")
    if planned in (None, ""):
        planned_days = None
    else:
        try:
            planned_days = int(planned)
        except (TypeError, ValueError):
            raise ValueError("planned_days 必须是整数") from None
        if planned_days < 0:
            raise ValueError("planned_days 不能为负数")
    database = get_db()
    experiment_id = database.create_growth_experiment(
        name=name,
        cell_line=cell_line,
        started_at=started.isoformat(timespec="seconds"),
        planned_days=planned_days,
        note=str(payload.get("note") or "").strip(),
    )
    return jsonify(
        {
            "ok": True,
            "experiment": database.get_growth_experiment(experiment_id),
            "plot_available": growth_plot.PLOT_AVAILABLE,
        }
    )


@app.get("/api/growth/experiments/<int:experiment_id>")
@api_route
def get_growth_experiment(experiment_id: int):
    database = get_db()
    experiment = database.get_growth_experiment(experiment_id)
    if experiment is None:
        return jsonify({"ok": False, "error": f"生长实验不存在：{experiment_id}"}), 404
    return jsonify(
        {
            "ok": True,
            "experiment": experiment,
            "arms": database.list_growth_arms(experiment_id),
            "measurements": database.list_growth_measurements(experiment_id),
            "plot_available": growth_plot.PLOT_AVAILABLE,
        }
    )


@app.patch("/api/growth/experiments/<int:experiment_id>")
@api_route
def update_growth_experiment(experiment_id: int):
    database = get_db()
    experiment = database.get_growth_experiment(experiment_id)
    if experiment is None:
        return jsonify({"ok": False, "error": f"生长实验不存在：{experiment_id}"}), 404
    payload = _payload()
    status = payload.get("status")
    note = payload.get("note")
    if status in (None, "") and note is None:
        raise ValueError("没有需要更新的字段（status / note）")
    database.update_growth_experiment(
        experiment_id,
        status=str(status).strip().upper() if status not in (None, "") else None,
        note=note,
    )
    return jsonify(
        {
            "ok": True,
            "experiment": database.get_growth_experiment(experiment_id),
        }
    )


@app.post("/api/growth/experiments/<int:experiment_id>/arms")
@api_route
def add_growth_arms(experiment_id: int):
    database = get_db()
    experiment = database.get_growth_experiment(experiment_id)
    if experiment is None:
        return jsonify({"ok": False, "error": f"生长实验不存在：{experiment_id}"}), 404
    payload = _payload()
    raw_arms = payload.get("arms")
    if raw_arms is None:
        raw_arms = [
            {
                "batch_id": payload.get("batch_id"),
                "condition": payload.get("condition", ""),
                "note": payload.get("note", ""),
            }
        ]
    if not isinstance(raw_arms, list) or not raw_arms:
        raise ValueError("arms 必须是非空列表")
    created = []
    for index, item in enumerate(raw_arms, 1):
        if not isinstance(item, dict):
            raise ValueError(f"第 {index} 个瓶必须是对象")
        batch_id = str(item.get("batch_id") or "").strip()
        if not batch_id:
            raise ValueError(f"第 {index} 个瓶缺少 batch_id")
        batch = database.get_batch(batch_id)
        if batch is None:
            raise ValueError(f"批次不存在：{batch_id}")
        if str(batch.get("cell_line") or "") != str(experiment.get("cell_line") or ""):
            raise ValueError(
                f"批次 {batch_id} 的细胞系 {batch.get('cell_line')} 与实验 "
                f"{experiment.get('cell_line')} 不一致"
            )
        arm_id = database.add_growth_arm(
            experiment_id,
            batch_id,
            condition=str(item.get("condition") or "").strip(),
            note=str(item.get("note") or "").strip(),
        )
        created.append(arm_id)
    return jsonify(
        {
            "ok": True,
            "arm_ids": created,
            "arms": database.list_growth_arms(experiment_id),
        }
    )


@app.post("/api/growth/experiments/<int:experiment_id>/measurements")
@api_route
def record_growth_measurements(experiment_id: int):
    database = get_db()
    experiment = database.get_growth_experiment(experiment_id)
    if experiment is None:
        return jsonify({"ok": False, "error": f"生长实验不存在：{experiment_id}"}), 404
    payload = _payload()
    measured_at = _parse_datetime(payload.get("measured_at"), "测量时间 measured_at")
    started = _parse_datetime(experiment.get("started_at"), "实验开始时间")
    if measured_at < started:
        raise ValueError("测量时间不能早于实验开始时间")
    items = payload.get("measurements")
    if not isinstance(items, list) or not items:
        raise ValueError("measurements 必须是非空列表")
    arms = {arm["arm_id"]: arm for arm in database.list_growth_arms(experiment_id)}
    thresholds = functions.thresholds_from_config(
        database.get_process_configs(on_date=measured_at.date())
    )
    operator = str(payload.get("operator") or "").strip()
    shared_note = str(payload.get("note") or "").strip()
    rows = []
    seen_arms = set()
    for index, item in enumerate(items, 1):
        if not isinstance(item, dict):
            raise ValueError(f"第 {index} 条测量必须是对象")
        try:
            arm_id = int(item.get("arm_id"))
        except (TypeError, ValueError):
            raise ValueError(f"第 {index} 条测量缺少合法的 arm_id") from None
        arm = arms.get(arm_id)
        if arm is None:
            raise ValueError(f"第 {index} 条测量的 arm_id={arm_id} 不属于这个实验")
        if arm_id in seen_arms:
            raise ValueError(f"arm_id={arm_id} 在一次提交里出现了多次")
        seen_arms.add(arm_id)
        counts = _parse_counts(item.get("raw_counts", item.get("counts")))
        ok, message = functions.analyze_reliability(counts, thresholds)
        metrics = functions.reliability_metrics(counts)
        rows.append(
            {
                "arm_id": arm_id,
                "batch_id": arm["batch_id"],
                "counts": counts,
                "metrics": metrics,
                "verdict": functions.reliability_level(ok, message).upper(),
                "message": message,
                "note": str(item.get("note") or "").strip(),
            }
        )
    created = database.record_growth_measurements(
        experiment_id=experiment_id,
        measured_at=measured_at.isoformat(timespec="seconds"),
        operator=operator,
        note=shared_note,
        rows=rows,
    )
    results = []
    for row, created_item in zip(rows, created):
        results.append(
            {
                "measurement_id": created_item["measurement_id"],
                "action_id": created_item["action_id"],
                "arm_id": row["arm_id"],
                "batch_id": row["batch_id"],
                "raw_counts": row["counts"],
                "avg_density": _round(row["metrics"].get("avg"), 6),
                "rd": _round(row["metrics"].get("rd"), 6),
                "cv": _round(row["metrics"].get("cv"), 6),
                "n": row["metrics"].get("n"),
                "verdict": row["verdict"],
                "message": row["message"],
                "note": row["note"],
            }
        )
    return jsonify(
        {
            "ok": True,
            "experiment_id": experiment_id,
            "measured_at": measured_at.isoformat(timespec="seconds"),
            "measurements": results,
        }
    )


@app.get("/api/growth/experiments/<int:experiment_id>/series")
@api_route
def growth_series(experiment_id: int):
    database = get_db()
    experiment = database.get_growth_experiment(experiment_id)
    if experiment is None:
        return jsonify({"ok": False, "error": f"生长实验不存在：{experiment_id}"}), 404
    include_warning = _bool_arg("include_warning")
    include_error = _bool_arg("include_error")
    series = _growth_series(
        experiment,
        database.list_growth_arms(experiment_id),
        database.list_growth_measurements(experiment_id),
        include_warning=include_warning,
        include_error=include_error,
    )
    return jsonify(
        {
            "ok": True,
            **series,
            "filters": {
                "include_warning": include_warning,
                "include_error": include_error,
            },
            "plot_available": growth_plot.PLOT_AVAILABLE,
        }
    )


@app.get("/api/growth/experiments/<int:experiment_id>/plot.png")
@api_route
def growth_plot_png(experiment_id: int):
    database = get_db()
    experiment = database.get_growth_experiment(experiment_id)
    if experiment is None:
        return jsonify({"ok": False, "error": f"生长实验不存在：{experiment_id}"}), 404
    scale = str(request.args.get("scale") or "linear").strip().lower()
    if scale not in ("linear", "log"):
        raise ValueError("scale 只能是 linear 或 log")
    if not growth_plot.PLOT_AVAILABLE:
        return (
            jsonify(
                {
                    "ok": False,
                    "plot_available": False,
                    "error": "生长曲线绘图尚未实现；请实现 server/growth_plot.py"
                    "（接口见 docs/growth-plot-interface.md）",
                }
            ),
            501,
        )
    include_warning = _bool_arg("include_warning")
    include_error = _bool_arg("include_error")
    series = _growth_series(
        experiment,
        database.list_growth_arms(experiment_id),
        database.list_growth_measurements(experiment_id),
        include_warning=include_warning,
        include_error=include_error,
    )
    try:
        png = growth_plot.render_growth_plot(series, scale=scale)
    except NotImplementedError as exc:
        return (
            jsonify(
                {
                    "ok": False,
                    "plot_available": False,
                    "error": str(exc),
                }
            ),
            501,
        )
    if not isinstance(png, (bytes, bytearray)) or not bytes(png).startswith(b"\x89PNG\r\n\x1a\n"):
        return (
            jsonify(
                {
                    "ok": False,
                    "error": "render_growth_plot 必须返回 PNG 字节",
                }
            ),
            500,
        )
    return send_file(io.BytesIO(bytes(png)), mimetype="image/png", max_age=0)


# --------------------------------------------------------------------------
# 标签
# --------------------------------------------------------------------------

@app.get("/api/label/<filename>")
def get_label(filename: str):
    if not LABEL_NAME_RE.match(filename):
        abort(400, description="非法文件名")
    out_dir = settings_module.get_settings().label_out_dir.resolve()
    path = (out_dir / filename).resolve()
    if path.parent != out_dir or not path.is_file():
        abort(404, description="标签不存在")
    return send_file(
        path,
        mimetype="image/bmp",
        as_attachment=request.args.get("download") == "1",
        download_name="label.bmp",
        max_age=0,
    )


@app.get("/api/preview/<filename>")
def get_label_preview(filename: str):
    """给界面用的 PNG 预览。

    原图是 1 bit BMP（打印用），但部分 Flutter 环境解码 BMP 不可靠，
    客户端预览统一走这个接口，打印/下载仍用 /api/label/。
    """
    if not LABEL_NAME_RE.match(filename):
        abort(400, description="非法文件名")
    out_dir = settings_module.get_settings().label_out_dir.resolve()
    path = (out_dir / filename).resolve()
    if path.parent != out_dir or not path.is_file():
        abort(404, description="标签不存在")

    with Image.open(path) as image:
        buffer = io.BytesIO()
        image.convert("L").save(buffer, format="PNG")
    buffer.seek(0)
    return send_file(buffer, mimetype="image/png", max_age=0)


# --------------------------------------------------------------------------
# 工艺设置页（HTML 表单，实验员用手机即可改）
# --------------------------------------------------------------------------

EDITABLE_CONFIG_KEYS = tuple(
    [f"seeding.c2.{index}" for index in range(1, 8)]
    + [
        "seeding.c2.default",
        "qc.rd.normal",
        "qc.rd.warn",
        "qc.cv.normal",
        "qc.cv.warn",
        "qc.ci.halfwidth",
        "batch.id_template",
        "batch.default_type",
        "transfection.vessel_label",
        "transfection.dna_ug_per_vessel",
        "transfection.dna_stock_ug_per_ul",
        "transfection.pei_stock_mg_per_ml",
        "transfection.pei_dna_mass_ratio",
        "transfection.complex_volume_ml",
        "transfection.complex_volume_mode",
        "transfection.dna_diluent_share_percent",
        "transfection.min_pipette_volume_ul",
        "transfection.overage_percent",
    ]
)


def _render_settings(
    message: str | None = None,
    error: str | None = None,
    status: int = 200,
    on_date: dt.date | None = None,
):
    database = get_db()
    on_date = on_date or dt.date.today()
    config = database.get_process_configs(on_date=on_date)
    html = settings_page.render(
        config=config,
        recent=database.get_recent_config_changes(limit=15),
        on_date=on_date.isoformat(),
        preview=_config_preview(config, on_date),
        message=message,
        error=error,
        home_url=_web_home_url(),
    )
    return html, status


@app.get("/settings")
def settings_form():
    if request.args.get("saved"):
        saved_date = request.args.get("date")
        try:
            on_date = dt.date.fromisoformat(saved_date) if saved_date else dt.date.today()
        except ValueError:
            on_date = dt.date.today()
        return _render_settings(
            message="已保存，新配置从生效日期起用于计算", on_date=on_date
        )
    return _render_settings()


@app.post("/settings")
def settings_submit():
    form = request.form
    items = {
        key: value.strip()
        for key, value in form.items()
        if key in EDITABLE_CONFIG_KEYS and str(value).strip() != ""
    }
    if not items:
        return _render_settings(error="没有填写任何需要修改的参数", status=400)

    try:
        cleaned = _validate_config_items(items)
        effective_from = _parse_date(form.get("effective_from"))
        updated_by = str(form.get("updated_by") or "").strip()

        database = get_db()
        merged = database.get_process_configs(on_date=effective_from)
        merged.update({key: str(value) for key, value in cleaned.items()})
        functions.thresholds_from_config(merged)

        database.set_process_configs(cleaned, effective_from=effective_from, updated_by=updated_by)
        log.info("设置页更新工艺配置 %s（生效 %s，操作人 %s）", cleaned, effective_from, updated_by or "-")
    except ValueError as exc:
        return _render_settings(error=str(exc), status=400)

    return redirect(url_for("settings_form", saved=1, date=effective_from.isoformat()))


def _resolve_bind() -> tuple[str, int]:
    """监听地址；允许用 SPLITEMATE_HOST / SPLITEMATE_PORT 临时覆盖。"""
    conf = settings_module.get_settings().server
    host = str(os.environ.get("SPLITEMATE_HOST") or conf["host"])
    port = int(os.environ.get("SPLITEMATE_PORT") or conf["port"])
    return host, port


def _check_port_available(host: str, port: int) -> None:
    """启动前先试绑一次，把"端口被占"变成一句能看懂的话。"""
    import socket

    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        probe.bind((host, port))
    except OSError:
        raise SystemExit(
            f"端口 {port} 已被其他程序占用（{host}:{port}）。\n"
            "  1) 修改 config.toml 中的 server.port；或\n"
            f"  2) 临时换端口：SPLITEMATE_PORT=8011 python server/app.py\n"
            f"  查询占用者：sudo ss -lntp 'sport = :{port}'"
        ) from None
    finally:
        probe.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    bind_host, bind_port = _resolve_bind()
    _check_port_available(bind_host, bind_port)
    conf = settings_module.get_settings().server
    import socket as _socket

    shown = "127.0.0.1" if bind_host in ("0.0.0.0", "::") else bind_host
    print(f"SplitMate 已启动：http://{shown}:{bind_port}   工艺设置页 /settings")
    if bind_host in ("0.0.0.0", "::"):
        lan_ip = ""
        try:
            # UDP connect 不会真的发包，只用来让内核选出出口网卡地址
            with _socket.socket(_socket.AF_INET, _socket.SOCK_DGRAM) as probe:
                probe.connect(("8.8.8.8", 80))
                lan_ip = probe.getsockname()[0]
        except OSError:
            lan_ip = ""
        if lan_ip and not lan_ip.startswith("127."):
            print(f"局域网访问：http://{lan_ip}:{bind_port}（手机同一 WiFi 可用）")
    app.run(host=bind_host, port=bind_port, debug=bool(conf["debug"]))

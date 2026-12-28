"""SplitMate HTTP API。

端点一览：
  GET  /                        欢迎页（文本）
  GET  /api/health              健康检查
  GET  /api/config              工艺配置（可选 ?date=YYYY-MM-DD 查看某天生效值）
  POST /api/config              修改工艺配置（按 effective_from 生效，带审计字段）
  GET  /api/batches             批次列表（含父批次）
  GET  /api/batches/<batch_id>  单个批次详情 + 谱系 + 动作流水
  POST /api/passage/calc        只计算：可靠度判定 + 平均密度 + 配方（不写库、不生成标签）
  POST /api/passage             计算 + 记录 + 生成标签（一个事务）
  POST /api/density/plan        细胞用途 → 目标密度（只算不写；算法未接入时 501）
  GET  /api/transfection/defaults DNA/PEI 计算器的 SOP 默认值
  POST /api/transfection/calc   只算 DNA/PEI 用量（不写库）
  GET  /api/label/<filename>    标签图片（?download=1 强制下载）

约定：
  * 业务结果一律 200 + ok 字段；参数错误 400；内部错误 500。
  * 可靠度判定未通过时默认不写库，需要客户端显式传 force=true 才记录。
"""
from __future__ import annotations

import datetime as dt
import functools
import logging
import os
import re
from pathlib import Path

from flask import Flask, abort, jsonify, redirect, request, send_file, url_for

import io

import PIL.Image as Image

import density
import functions
import growth_plot
import manage_database as db_module
import pending_counts as pending_module
import settings as settings_module
import settings_page
import transfection

log = logging.getLogger(__name__)

app = Flask(__name__)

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
        '<a href="/api/health">健康检查</a> · '
        "说明见 docs/plan.md"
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
                if key == "transfection.overage_percent":
                    if not 0 <= value <= upper:
                        raise ValueError(
                            f"转染损耗余量 {key}={value} 超出合理范围 [0, {upper:g}]"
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
        }
    )


@app.post("/api/transfection/calc")
@api_route
def transfection_calc():
    """只算 DNA/PEI 用量：不写库、不生成标签、不改变批次。"""
    payload = _payload()
    on_date = _parse_date(payload.get("date"))
    config = get_db().get_process_configs(prefix="transfection.", on_date=on_date)
    defaults = transfection.defaults_from_config(config)

    merged = dict(defaults)
    defaults_used: list[str] = []
    for field in defaults:
        value = payload.get(field)
        if value is None or (isinstance(value, str) and not value.strip()):
            defaults_used.append(field)
        else:
            merged[field] = value
    for field in ("vessels", "cells_per_vessel"):
        value = payload.get(field)
        if value is not None and not (isinstance(value, str) and not value.strip()):
            merged[field] = value

    result = transfection.calculate(merged)
    result["date"] = on_date.isoformat()
    result["defaults_used"] = defaults_used
    return jsonify({"ok": True, **result})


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

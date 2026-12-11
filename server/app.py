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
import manage_database as db_module
import settings as settings_module
import settings_page

log = logging.getLogger(__name__)

app = Flask(__name__)

LABEL_NAME_RE = re.compile(r"^[A-Za-z0-9]{1,32}\.bmp$")

# 允许通过接口修改的工艺键前缀；其余键拒绝，避免写入无意义配置
NUMERIC_CONFIG_PREFIXES = ("seeding.", "qc.")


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


# --------------------------------------------------------------------------
# 核心计算
# --------------------------------------------------------------------------

def _compute(payload: dict) -> dict:
    """可靠度判定 + 配方计算，不产生任何副作用。"""
    counts = _parse_counts(payload.get("raw_counts"))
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


def _recipe_to_response(data: dict) -> dict:
    """把 _compute 的中间结构整理成对外的 200 响应体。"""
    recipe = data["recipe"]
    reliability = data["reliability"]
    response = {
        "ok": True,
        "date": data["date"],
        "counts": data["counts"],
        "reliability": reliability,
        "recipe": recipe,
        "warnings": [],
    }
    if not reliability["ok"]:
        response["warnings"].append(f'可靠度判定未通过：{reliability["message"]}')
    if not recipe["feasible"]:
        response["warnings"].append(
            f'需要取用的原液体积 {recipe["v1"]} mL 超过目标体积 {recipe["v2"]} mL，'
            "说明实测密度偏低或目标体积偏小，该配方无解"
        )
    return response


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
            "note": "这些是示例初始值，请按本实验室工艺修改",
        }
    )


def _validate_config_items(items: dict) -> dict:
    cleaned: dict = {}
    for raw_key, raw_value in items.items():
        key = str(raw_key).strip()
        if not key:
            raise ValueError("配置项 key 不能为空")
        if key.startswith(NUMERIC_CONFIG_PREFIXES):
            try:
                value = float(raw_value)
            except (TypeError, ValueError):
                raise ValueError(f"配置项 {key} 必须是数字：{raw_value}") from None
            if key.startswith("seeding.c2.") and not 0 < value < 10:
                raise ValueError(f"接种密度 {key}={value} 超出合理范围 (0, 10)")
            if key.startswith("qc.") and not 0 <= value <= 1:
                raise ValueError(f"QC 阈值 {key}={value} 超出合理范围 [0, 1]")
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

    return jsonify(
        {
            "ok": True,
            "effective_from": effective_from.isoformat(),
            "updated": {key: str(value) for key, value in cleaned.items()},
            "config": database.get_process_configs(on_date=effective_from),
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
# 传代
# --------------------------------------------------------------------------

@app.post("/api/passage/calc")
@api_route
def passage_calc():
    """只算不记，用于客户端"先看结果再决定"的交互。"""
    return jsonify(_recipe_to_response(_compute(_payload())))


@app.post("/api/passage")
@api_route
def create_passage():
    """计算 → 生成标签 → 一个事务写入批次 / 动作 / 计数记录。"""
    payload = _payload()
    data = _compute(payload)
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

    force = bool(payload.get("force"))
    if not data["reliability"]["ok"] and not force:
        response.update(
            {
                "recorded": False,
                "batch_id": None,
                "action_id": None,
                "label": None,
                "hint": "如确认数据可用，请在请求中加入 force=true 强制记录",
            }
        )
        return jsonify(response)

    close_parent = bool(payload.get("close_parent"))
    operator = str(payload.get("operator") or "").strip()
    note = str(payload.get("note") or "").strip()
    parent_batch_id = str(payload.get("parent_batch_id") or "").strip() or None
    on_date = _parse_date(payload.get("date"))
    database = get_db()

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
            verdict="OK" if data["reliability"]["ok"] else "FORCED",
            details=data["reliability"]["message"],
            c2=recipe["c2"],
            v2=recipe["v2"],
            v1=recipe["v1"],
            medium=recipe["medium"],
            label_path=label_path,
            label_fields=label_fields,
            params={
                "target_volume_ml": recipe["v2"],
                "c2": recipe["c2"],
                "forced": (not data["reliability"]["ok"]) and force,
            },
        )
    except Exception:
        # 写库失败时把刚生成的图片删掉，避免留下孤儿文件
        Path(label_path).unlink(missing_ok=True)
        raise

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
        "batch.id_template",
        "batch.default_type",
    ]
)


def _render_settings(message: str | None = None, error: str | None = None, status: int = 200):
    database = get_db()
    html = settings_page.render(
        config=database.get_process_configs(),
        recent=database.get_recent_config_changes(limit=15),
        on_date=dt.date.today().isoformat(),
        message=message,
        error=error,
    )
    return html, status


@app.get("/settings")
def settings_form():
    if request.args.get("saved"):
        return _render_settings(message="已保存，新配置从生效日期起用于计算")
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

    return redirect(url_for("settings_form", saved=1))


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

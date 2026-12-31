"""把现有 Flask 路由按 /api 与页面拆成两个独立应用。

生产环境：
  * API 服务运行 api_app.py，监听 8010，只注册 /api 路由；
  * WebUI 页面服务运行 web_app.py，监听 8551，只注册页面路由；
  * Flet 主界面监听 8550，通过 8010 访问 API、通过 8551 打开页面。
"""
from __future__ import annotations

import re
import json

from flask import Flask, jsonify, request

import settings as settings_module
import app as base_app_module


def _is_api_path(path: str) -> bool:
    return path == "/api" or path.startswith("/api/")


def _copy_common(target: Flask) -> None:
    target.config.update(base_app_module.app.config)

    @target.before_request
    def _reload_settings():
        settings_module.get_settings().reload_if_changed()

    @target.after_request
    def _allow_cross_origin(response):
        response.headers.setdefault("Access-Control-Allow-Origin", "*")
        response.headers.setdefault(
            "Access-Control-Allow-Methods", "GET, POST, PATCH, OPTIONS"
        )
        response.headers.setdefault("Access-Control-Allow-Headers", "Content-Type")
        return response


def _make_subset(*, api: bool) -> Flask:
    target = Flask(__name__)
    _copy_common(target)
    for rule in base_app_module.app.url_map.iter_rules():
        if rule.endpoint == "static":
            continue
        if _is_api_path(rule.rule) != api:
            continue
        methods = sorted((rule.methods or set()) - {"HEAD", "OPTIONS"})
        target.add_url_rule(
            rule.rule,
            endpoint=rule.endpoint,
            view_func=base_app_module.app.view_functions[rule.endpoint],
            methods=methods or None,
            defaults=rule.defaults,
            strict_slashes=rule.strict_slashes,
            subdomain=rule.subdomain,
        )
    return target


def make_api_app() -> Flask:
    api_app = _make_subset(api=True)
    api_app.json.ensure_ascii = True

    def api_index_payload():
        return {
            "ok": True,
            "service": "SplitMate API",
            "version": base_app_module.functions.VERSION,
            "api": "/api",
            "health": "/api/health",
            "endpoints": sorted(
                {
                    rule.rule
                    for rule in api_app.url_map.iter_rules()
                    if rule.endpoint != "static"
                }
            ),
        }

    @api_app.get("/")
    def api_index():
        return jsonify(api_index_payload())

    @api_app.errorhandler(404)
    def _not_found(_error):
        return jsonify({"ok": False, "error": "Not found"}), 404

    @api_app.errorhandler(405)
    def _method_not_allowed(_error):
        return jsonify({"ok": False, "error": "Method not allowed"}), 405

    @api_app.errorhandler(500)
    def _internal_error(_error):
        return jsonify({"ok": False, "error": "Internal server error"}), 500

    _cjk = re.compile(r"[\u3400-\u9fff]")

    def _english_error(status: int, message: str) -> str:
        if "缺少必需列" in message:
            return "Missing required columns"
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

    @api_app.after_request
    def _english_api_errors(response):
        if response.is_json:
            response.headers["Content-Type"] = "application/json; charset=utf-8"
        # Flet 内部客户端显式请求本地化错误；外部调用默认返回英文。
        if request.headers.get("X-SplitMate-Client", "").lower() == "flet":
            return response
        if not response.is_json or response.status_code < 400:
            return response
        data = response.get_json(silent=True)
        if not isinstance(data, dict):
            return response
        message = data.get("error")
        if data.get("ok") is False and isinstance(message, str) and _cjk.search(message):
            data["error"] = _english_error(response.status_code, message)
            response.set_data(
                json.dumps(data, ensure_ascii=True, separators=(",", ":"))
            )
            response.headers["Content-Type"] = "application/json; charset=utf-8"
        return response

    return api_app


def make_web_app() -> Flask:
    return _make_subset(api=False)

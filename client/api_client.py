"""SplitMate HTTP 客户端封装。

界面层只依赖这个类，不直接拼 URL；将来加接口、换 base_url 或加重试都只改这里。

两个地址概念，别混：
    base_url          服务端视角（Python 里用 requests 请求），网页版就是服务端自己
    browser_base_url  浏览器视角（<img src> 之类），手机访问时必须写局域网 IP

桌面单机时两者相同；通过反向代理 / 端口转发访问时才会不一样。
"""
from __future__ import annotations

from urllib.parse import urlencode, urlsplit

import requests


class ApiError(RuntimeError):
    """服务端返回错误，或网络不可达。"""

    def __init__(self, message: str, status: int | None = None, payload: dict | None = None):
        super().__init__(message)
        self.status = status
        self.payload = payload or {}

    @property
    def is_transport_error(self) -> bool:
        """True 表示根本没拿到 HTTP 响应（连不上 / 超时），而不是后端业务报错。"""
        return self.status is None


class SplitMateApi:
    def __init__(
        self,
        base_url: str = "http://127.0.0.1:8010",
        timeout: float = 10,
        browser_base_url: str = "",
        pages_base_url: str = "",
        health_timeout: float = 2.5,
    ) -> None:
        self.base_url = str(base_url or "").rstrip("/")
        # 浏览器取标签图片用的地址；留空表示和服务端地址相同
        self.browser_base_url = str(browser_base_url or "").rstrip("/") or self.base_url
        pages = str(pages_base_url or "").strip().rstrip("/")
        if not pages:
            parts = urlsplit(self.base_url)
            host = parts.hostname or "127.0.0.1"
            if ":" in host:
                host = f"[{host}]"
            pages = f"{parts.scheme or 'http'}://{host}:8551"
        self.pages_base_url = pages
        self.timeout = timeout
        # 健康检查要快：启动时用它判断"这个地址到底能不能用"，
        # 卡 10 秒会让人以为网页挂了。
        self.health_timeout = health_timeout
        self._session = requests.Session()
        # Flet 界面使用中文错误提示；外部 API 调用默认返回英文。
        self._session.headers["X-SplitMate-Client"] = "flet"
        # None = 还没测过；True/False = 上一次请求的连通性结论
        self.reachable: bool | None = None
        self.last_error = ""
        self._connection_listener = None

    # ---------- 连通性 ----------

    def set_connection_listener(self, listener) -> None:
        """注册一个 ``listener(reachable: bool)``，连通状态变化时回调。

        界面用它自动显示 / 隐藏「后端连不上」的横幅，不必每个接口单独判断。
        """
        self._connection_listener = listener

    def _mark_reachable(self, reachable: bool, error: str = "") -> None:
        changed = self.reachable is not reachable
        self.reachable = reachable
        self.last_error = error
        listener = self._connection_listener
        if changed and callable(listener):
            try:
                listener(reachable)
            except Exception:  # noqa: BLE001 - 回调出问题不能连累请求本身
                pass

    # ---------- 底层 ----------

    def _request(self, method: str, path: str, timeout: float | None = None, **kwargs):
        url = f"{self.base_url}{path}"
        try:
            response = self._session.request(
                method, url, timeout=self.timeout if timeout is None else timeout, **kwargs
            )
        except requests.RequestException as exc:
            self._mark_reachable(False, str(exc))
            raise ApiError(f"无法连接服务端 {url}：{exc}") from exc

        # 只要拿到 HTTP 响应，就说明网络是通的；5xx 是后端自己的问题
        self._mark_reachable(True)

        try:
            data = response.json()
        except ValueError:
            data = None

        if response.status_code >= 400:
            message = (data or {}).get("error") or response.text or f"HTTP {response.status_code}"
            raise ApiError(message, response.status_code, data)
        return data

    # ---------- 接口 ----------

    def health(self) -> dict:
        return self._request("GET", "/api/health", timeout=self.health_timeout)

    def get_config(self, on_date: str | None = None) -> dict:
        params = {"date": on_date} if on_date else None
        return self._request("GET", "/api/config", params=params)

    def update_config(self, items: dict, updated_by: str = "", effective_from: str | None = None) -> dict:
        payload = {"items": items, "updated_by": updated_by}
        if effective_from:
            payload["effective_from"] = effective_from
        return self._request("POST", "/api/config", json=payload)

    def transfection_defaults(self, on_date: str | None = None) -> dict:
        params = {"date": on_date} if on_date else None
        return self._request("GET", "/api/transfection/defaults", params=params)

    def transfection_calc(self, **fields) -> dict:
        """DNA/PEI 只算不写；空值不发送，由服务端回落到当前 SOP 默认值。"""
        payload = {
            key: value
            for key, value in fields.items()
            if value is not None and not (isinstance(value, str) and not value.strip())
        }
        return self._request("POST", "/api/transfection/calc", json=payload)

    def transfection_record(self, **fields) -> dict:
        """保存一次转染记录；空字符串不发送，布尔值（如 create_output）保留。"""
        payload = {
            key: value
            for key, value in fields.items()
            if value is not None and not (isinstance(value, str) and not value.strip())
        }
        return self._request("POST", "/api/transfection/runs", json=payload)

    def list_transfection_runs(self, batch_id: str | None = None, limit: int = 20) -> list[dict]:
        params: dict = {"limit": limit}
        if batch_id:
            params["batch_id"] = batch_id
        return (
            self._request("GET", "/api/transfection/runs", params=params) or {}
        ).get("runs", [])

    def get_transfection_run(self, run_id: int) -> dict:
        return (
            self._request("GET", f"/api/transfection/runs/{int(run_id)}") or {}
        ).get("run", {})

    def list_transfection_measurements(self, run_id: int) -> list[dict]:
        return (
            self._request(
                "GET", f"/api/transfection/runs/{int(run_id)}/measurements"
            )
            or {}
        ).get("measurements", [])

    def record_transfection_measurement(self, run_id: int, **fields) -> dict:
        """记录效率/存活率；空字符串不发送。"""
        payload = {
            key: value
            for key, value in fields.items()
            if value is not None and not (isinstance(value, str) and not value.strip())
        }
        return self._request(
            "POST",
            f"/api/transfection/runs/{int(run_id)}/measurements",
            json=payload,
        )

    def list_pending(self) -> list[dict]:
        return (self._request("GET", "/api/pending") or {}).get("sessions", [])

    def analyze_pending(self, session_key: str) -> dict:
        return self._request(
            "POST", "/api/pending/analyze", json={"session_key": session_key}
        )

    def record_statistical_review(self, session_key: str) -> dict:
        return self._request(
            "POST", "/api/passage", json={"review_session_key": session_key}
        )

    def list_growth_experiments(self) -> list[dict]:
        return (
            self._request("GET", "/api/growth/experiments") or {}
        ).get("experiments", [])

    def create_growth_experiment(
        self,
        *,
        name: str,
        cell_line: str,
        started_at: str,
        planned_days: int | None = None,
        note: str = "",
    ) -> dict:
        payload = {
            "name": name,
            "cell_line": cell_line,
            "started_at": started_at,
            "note": note,
        }
        if planned_days is not None:
            payload["planned_days"] = planned_days
        return self._request("POST", "/api/growth/experiments", json=payload)

    def get_growth_experiment(self, experiment_id: int) -> dict:
        return self._request("GET", f"/api/growth/experiments/{experiment_id}")

    def update_growth_experiment(
        self,
        experiment_id: int,
        *,
        status: str | None = None,
        note: str | None = None,
    ) -> dict:
        payload: dict = {}
        if status is not None:
            payload["status"] = status
        if note is not None:
            payload["note"] = note
        return self._request(
            "PATCH", f"/api/growth/experiments/{experiment_id}", json=payload
        )

    def add_growth_arm(
        self,
        experiment_id: int,
        *,
        batch_id: str,
        condition: str = "",
        note: str = "",
    ) -> dict:
        return self._request(
            "POST",
            f"/api/growth/experiments/{experiment_id}/arms",
            json={"batch_id": batch_id, "condition": condition, "note": note},
        )

    def record_growth_measurements(
        self,
        experiment_id: int,
        *,
        measured_at: str,
        operator: str = "",
        note: str = "",
        measurements: list[dict],
    ) -> dict:
        return self._request(
            "POST",
            f"/api/growth/experiments/{experiment_id}/measurements",
            json={
                "measured_at": measured_at,
                "operator": operator,
                "note": note,
                "measurements": measurements,
            },
        )

    def get_growth_series(
        self,
        experiment_id: int,
        *,
        include_warning: bool = True,
        include_error: bool = True,
    ) -> dict:
        return self._request(
            "GET",
            f"/api/growth/experiments/{experiment_id}/series",
            params={
                "include_warning": int(include_warning),
                "include_error": int(include_error),
            },
        )

    def growth_plot_url(
        self,
        experiment_id: int,
        *,
        scale: str = "linear",
        include_warning: bool = True,
        include_error: bool = True,
    ) -> str:
        query = urlencode(
            {
                "scale": scale,
                "include_warning": int(include_warning),
                "include_error": int(include_error),
            }
        )
        return (
            f"{self.browser_base_url}/api/growth/experiments/{experiment_id}/plot.png?{query}"
        )

    def list_batches(self, status: str | None = None, limit: int = 200) -> list[dict]:
        params: dict = {"limit": limit}
        if status:
            params["status"] = status
        return (self._request("GET", "/api/batches", params=params) or {}).get("batches", [])

    def get_batch(self, batch_id: str) -> dict:
        return self._request("GET", f"/api/batches/{batch_id}")

    def update_batch_status(self, batch_id: str, status: str, note: str | None = None) -> dict:
        payload: dict = {"status": status}
        if note is not None:
            payload["note"] = note
        return self._request("PATCH", f"/api/batches/{batch_id}", json=payload)

    def get_tree(self, batch_id: str, depth: int = 10) -> dict:
        return self._request("GET", f"/api/tree/{batch_id}", params={"depth": depth})

    def passages_due(self, on_date: str | None = None) -> dict:
        params = {"date": on_date} if on_date else None
        return self._request("GET", "/api/passages/due", params=params)

    def passage_calc(
        self,
        raw_counts,
        target_volume_ml: float | None = None,
        *,
        date: str | None = None,
        target_density: float | None = None,
        mix_type: str | None = None,
        additive: str = "",
        culture_type: str = "",
        bottles: list[dict] | None = None,
    ) -> dict:
        payload = {
            "raw_counts": raw_counts,
            "additive": additive,
            "culture_type": culture_type,
        }
        if target_volume_ml is not None:
            payload["target_volume_ml"] = target_volume_ml
        if bottles is not None:
            payload["bottles"] = bottles
        if date:
            payload["date"] = date
        if target_density:
            payload["target_density"] = target_density
        if mix_type:
            payload["mix_type"] = mix_type
        return self._request("POST", "/api/passage/calc", json=payload)

    def plan_density(
        self,
        *,
        log_phase_low: float,
        log_phase_high: float,
        expected_density: float,
        hours_until_sampling: float | None = None,
        interval_days: float | None = None,
        cell_line: str = "",
        use_case: str = "",
        current_density: float | None = None,
        target_volume_ml: float | None = None,
        doubling_time_h: float | None = None,
    ) -> dict:
        """细胞用途 → 目标密度。只算不写；算法未接入时服务端返回 501。"""
        payload: dict = {
            "cell_line": cell_line,
            "use_case": use_case,
            "log_phase_low": log_phase_low,
            "log_phase_high": log_phase_high,
            "expected_density": expected_density,
        }
        if hours_until_sampling is not None:
            payload["hours_until_sampling"] = hours_until_sampling
        if interval_days is not None:
            payload["interval_days"] = interval_days
        if current_density is not None:
            payload["current_density"] = current_density
        if target_volume_ml is not None:
            payload["target_volume_ml"] = target_volume_ml
        if doubling_time_h is not None:
            payload["doubling_time_h"] = doubling_time_h
        return self._request("POST", "/api/density/plan", json=payload)

    def create_passage(
        self,
        raw_counts,
        target_volume_ml: float | None = None,
        *,
        cell_line: str,
        passage: int,
        parent_batch_id: str | None = None,
        operator: str = "",
        note: str = "",
        date: str | None = None,
        target_density: float | None = None,
        mix_type: str | None = None,
        additive: str = "",
        force: bool = False,
        close_parent: bool = False,
        culture_type: str = "",
        bottles: list[dict] | None = None,
    ) -> dict:
        payload = {
            "raw_counts": raw_counts,
            "cell_line": cell_line,
            "passage": passage,
            "parent_batch_id": parent_batch_id,
            "operator": operator,
            "note": note,
            "additive": additive,
            "force": force,
            "close_parent": close_parent,
            "culture_type": culture_type,
        }
        if target_volume_ml is not None:
            payload["target_volume_ml"] = target_volume_ml
        if bottles is not None:
            payload["bottles"] = bottles
        if date:
            payload["date"] = date
        if target_density:
            payload["target_density"] = target_density
        if mix_type:
            payload["mix_type"] = mix_type
        return self._request("POST", "/api/passage", json=payload)

    def preview_batch_id(
        self,
        *,
        cell_line: str = "",
        passage: int = 1,
        culture_type: str = "",
        operator: str = "",
        template: str | None = None,
        date: str | None = None,
    ) -> dict:
        payload = {
            "cell_line": cell_line,
            "passage": passage,
            "culture_type": culture_type,
            "operator": operator,
        }
        if template:
            payload["template"] = template
        if date:
            payload["date"] = date
        return self._request("POST", "/api/batch-id/preview", json=payload)

    # ---------- 资源地址 ----------

    def label_url(self, filename: str, download: bool = False) -> str:
        # 标签地址会被复制到浏览器/手机里打开，所以用浏览器视角的地址
        suffix = "?download=1" if download else ""
        return f"{self.browser_base_url}/api/label/{filename}{suffix}"

    def label_preview_url(self, filename: str) -> str:
        """界面预览用 PNG（BMP 在部分 Flutter 环境下渲染不出来）。"""
        return f"{self.browser_base_url}/api/preview/{filename}"

    def transfection_card_url(self, run_id: int) -> str:
        """可打印的转染操作卡（浏览器打开）。"""
        return f"{self.pages_base_url}/transfection/runs/{int(run_id)}/card"

    def transfection_plans_url(self) -> str:
        """转染实验方案页面（独立网页）。"""
        return f"{self.pages_base_url}/transfection/plans"

    def projects_url(self) -> str:
        """项目列表页面（独立网页）。"""
        return f"{self.pages_base_url}/projects"

    def new_project_url(self) -> str:
        return f"{self.pages_base_url}/projects/new"

    def project_url(self, project_id: int) -> str:
        return f"{self.pages_base_url}/projects/{int(project_id)}"

    def edit_project_url(self, project_id: int) -> str:
        return f"{self.pages_base_url}/projects/{int(project_id)}/edit"

    def transfection_plan_url(self, plan_id: int) -> str:
        return f"{self.pages_base_url}/transfection/plans/{int(plan_id)}"

    def transfection_plan_sheet_url(self, plan_id: int) -> str:
        return f"{self.pages_base_url}/transfection/plans/{int(plan_id)}/sheet"

    def transfection_plan_process_url(self, plan_id: int) -> str:
        return f"{self.pages_base_url}/transfection/plans/{int(plan_id)}/process"

    def transfection_plan_density_url(self, plan_id: int) -> str:
        return f"{self.pages_base_url}/transfection/plans/{int(plan_id)}/density"

    def transfection_plan_export_url(self, plan_id: int, fmt: str) -> str:
        return (
            f"{self.browser_base_url}/api/transfection/plans/"
            f"{int(plan_id)}/export.{fmt}"
        )

    def list_transfection_plans(self, limit: int = 200) -> list[dict]:
        data = self._request(
            "GET", f"/api/transfection/plans?limit={int(limit)}"
        )
        return data.get("plans") or []

    def get_transfection_plan(self, plan_id: int) -> dict:
        return self._request("GET", f"/api/transfection/plans/{int(plan_id)}")

    def update_transfection_plan(self, plan_id: int, payload: dict) -> dict:
        return self._request(
            "PATCH", f"/api/transfection/plans/{int(plan_id)}", json=payload
        )

    def create_transfection_plan(self, payload: dict) -> dict:
        return self._request("POST", "/api/transfection/plans", json=payload)

    def get_plan_density(self, plan_id: int) -> dict:
        return self._request(
            "GET", f"/api/transfection/plans/{int(plan_id)}/density"
        )

    def confirm_plan_density(self, plan_id: int, target_density: float) -> dict:
        return self._request(
            "POST",
            f"/api/transfection/plans/{int(plan_id)}/density/confirm",
            json={"target_density": target_density},
        )

    def recount_plan_density(
        self, plan_id: int, target_density: float, result_density: float
    ) -> dict:
        return self._request(
            "POST",
            f"/api/transfection/plans/{int(plan_id)}/density/recount",
            json={
                "target_density": target_density,
                "result_density": result_density,
            },
        )

    def commit_transfection_plan(self, plan_id: int, payload: dict) -> dict:
        return self._request(
            "POST",
            f"/api/transfection/plans/{int(plan_id)}/run",
            json=payload,
        )

    def get_plan_process(self, plan_id: int) -> dict:
        return self._request(
            "GET", f"/api/transfection/plans/{int(plan_id)}/process"
        )

    def save_plan_process(self, plan_id: int, payload: dict) -> dict:
        return self._request(
            "POST", f"/api/transfection/plans/{int(plan_id)}/process", json=payload
        )

    def add_plan_measurement(self, plan_id: int, payload: dict) -> dict:
        return self._request(
            "POST",
            f"/api/transfection/plans/{int(plan_id)}/measurements",
            json=payload,
        )

    def delete_plan_measurement(
        self, plan_id: int, measurement_id: int
    ) -> dict:
        return self._request(
            "DELETE",
            f"/api/transfection/plans/{int(plan_id)}/measurements/"
            f"{int(measurement_id)}",
        )

    def counts_url(self) -> str:
        """基础计数页面（独立网页）。"""
        return f"{self.pages_base_url}/counts"

    def list_projects(self, limit: int = 200) -> list[dict]:
        data = self._request("GET", f"/api/projects?limit={int(limit)}")
        return data.get("projects") or []

    def get_project_form_defaults(self) -> dict:
        return self._request("GET", "/api/projects/form-defaults").get("form") or {}

    def get_project(self, project_id: int) -> dict:
        return self._request("GET", f"/api/projects/{int(project_id)}")

    def get_project_edit_form(self, project_id: int) -> dict:
        return (
            self._request(
                "GET", f"/api/projects/{int(project_id)}/edit-form"
            ).get("form")
            or {}
        )

    def create_project(self, payload: dict) -> dict:
        return self._request("POST", "/api/projects", json=payload)

    def update_project(self, project_id: int, payload: dict) -> dict:
        return self._request(
            "PATCH", f"/api/projects/{int(project_id)}", json=payload
        )

    def create_project_group_plan(self, project_id: int, group_id: int) -> dict:
        return self._request(
            "POST",
            f"/api/projects/{int(project_id)}/groups/{int(group_id)}/plan",
        )

    def get_basic_count(self, count_id: int) -> dict:
        return self._request("GET", f"/api/basic-counts/{int(count_id)}")

    def list_basic_counts(self, limit: int = 100) -> list[dict]:
        data = self._request("GET", f"/api/basic-counts?limit={int(limit)}")
        return data.get("counts") or []

    def create_basic_count(
        self,
        *,
        raw_counts,
        measured_at: str,
        batch_id: str = "",
        cell_line: str = "",
        sample_name: str = "",
        viability=None,
        diameter=None,
        operator: str = "",
        note: str = "",
    ) -> dict:
        return self._request(
            "POST",
            "/api/basic-counts",
            json={
                "raw_counts": list(raw_counts),
                "measured_at": measured_at,
                "batch_id": batch_id,
                "cell_line": cell_line,
                "sample_name": sample_name,
                "viability": viability,
                "diameter": diameter,
                "operator": operator,
                "note": note,
            },
        )

    def get_basic_count_targets(self, count_id: int) -> dict:
        return self._request(
            "GET", f"/api/basic-counts/{int(count_id)}/targets"
        )

    def import_basic_count_growth(
        self,
        count_id: int,
        *,
        experiment_id: int,
        arm_id: int,
        measured_at: str,
    ) -> dict:
        return self._request(
            "POST",
            f"/api/basic-counts/{int(count_id)}/import-growth",
            json={
                "experiment_id": experiment_id,
                "arm_id": arm_id,
                "measured_at": measured_at,
            },
        )

    def import_basic_count_process(
        self,
        count_id: int,
        *,
        plan_id: int,
        condition_id: str,
        stage: str,
        measured_at: str,
    ) -> dict:
        return self._request(
            "POST",
            f"/api/basic-counts/{int(count_id)}/import-process",
            json={
                "plan_id": plan_id,
                "condition_id": condition_id,
                "stage": stage,
                "measured_at": measured_at,
            },
        )

    def transfection_tube_label_url(
        self, run_id: int, group_id: int, tube: str, download: bool = True
    ) -> str:
        """DNA/PEI 管标签 BMP 地址。"""
        suffix = "?download=1" if download else ""
        return (
            f"{self.browser_base_url}/api/transfection/runs/{int(run_id)}"
            f"/labels/{int(group_id)}/{tube}{suffix}"
        )

    @staticmethod
    def parse_counts(text: str) -> list[float]:
        """把"2.5 2.6 2.4"这类输入转成数字列表，非法时抛 ValueError。"""
        items = str(text).replace("，", " ").replace(",", " ").split()
        if not items:
            raise ValueError("请先输入计数值")
        return [float(item) for item in items]

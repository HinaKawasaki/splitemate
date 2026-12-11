"""SplitMate HTTP 客户端封装。

界面层只依赖这个类，不直接拼 URL；将来加接口、换 base_url 或加重试都只改这里。

两个地址概念，别混：
    base_url          服务端视角（Python 里用 requests 请求），网页版就是服务端自己
    browser_base_url  浏览器视角（<img src> 之类），手机访问时必须写局域网 IP

桌面单机时两者相同；通过反向代理 / 端口转发访问时才会不一样。
"""
from __future__ import annotations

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
        health_timeout: float = 2.5,
    ) -> None:
        self.base_url = str(base_url or "").rstrip("/")
        # 浏览器取标签图片用的地址；留空表示和服务端地址相同
        self.browser_base_url = str(browser_base_url or "").rstrip("/") or self.base_url
        self.timeout = timeout
        # 健康检查要快：启动时用它判断"这个地址到底能不能用"，
        # 卡 10 秒会让人以为网页挂了。
        self.health_timeout = health_timeout
        self._session = requests.Session()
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

    def get_config(self) -> dict:
        return self._request("GET", "/api/config")

    def update_config(self, items: dict, updated_by: str = "", effective_from: str | None = None) -> dict:
        payload = {"items": items, "updated_by": updated_by}
        if effective_from:
            payload["effective_from"] = effective_from
        return self._request("POST", "/api/config", json=payload)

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

    def passage_calc(
        self,
        raw_counts,
        target_volume_ml: float,
        *,
        date: str | None = None,
        target_density: float | None = None,
        mix_type: str | None = None,
        additive: str = "",
        culture_type: str = "",
    ) -> dict:
        payload = {
            "raw_counts": raw_counts,
            "target_volume_ml": target_volume_ml,
            "additive": additive,
            "culture_type": culture_type,
        }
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
        target_volume_ml: float,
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
    ) -> dict:
        payload = {
            "raw_counts": raw_counts,
            "target_volume_ml": target_volume_ml,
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

    @staticmethod
    def parse_counts(text: str) -> list[float]:
        """把"2.5 2.6 2.4"这类输入转成数字列表，非法时抛 ValueError。"""
        items = str(text).replace("，", " ").replace(",", " ").split()
        if not items:
            raise ValueError("请先输入计数值")
        return [float(item) for item in items]

"""SplitMate HTTP 客户端封装。

界面层只依赖这个类，不直接拼 URL；将来加接口、换 base_url 或加重试都只改这里。
"""
from __future__ import annotations

import requests


class ApiError(RuntimeError):
    """服务端返回错误，或网络不可达。"""

    def __init__(self, message: str, status: int | None = None, payload: dict | None = None):
        super().__init__(message)
        self.status = status
        self.payload = payload or {}


class SplitMateApi:
    def __init__(self, base_url: str = "http://127.0.0.1:8010", timeout: float = 10) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self._session = requests.Session()

    # ---------- 底层 ----------

    def _request(self, method: str, path: str, **kwargs):
        url = f"{self.base_url}{path}"
        try:
            response = self._session.request(method, url, timeout=self.timeout, **kwargs)
        except requests.RequestException as exc:
            raise ApiError(f"无法连接服务端 {url}：{exc}") from exc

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
        return self._request("GET", "/api/health")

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
        suffix = "?download=1" if download else ""
        return f"{self.base_url}/api/label/{filename}{suffix}"

    def label_preview_url(self, filename: str) -> str:
        """界面预览用 PNG（BMP 在部分 Flutter 环境下渲染不出来）。"""
        return f"{self.base_url}/api/preview/{filename}"

    @staticmethod
    def parse_counts(text: str) -> list[float]:
        """把"2.5 2.6 2.4"这类输入转成数字列表，非法时抛 ValueError。"""
        items = str(text).replace("，", " ").replace(",", " ").split()
        if not items:
            raise ValueError("请先输入计数值")
        return [float(item) for item in items]

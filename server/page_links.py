"""WebUI 页面里指向数据 API 的绝对地址。"""
from __future__ import annotations

import os


def api_base_url() -> str:
    return (
        str(os.environ.get("SPLITEMATE_API") or "").strip().rstrip("/")
        or "http://127.0.0.1:8010"
    )

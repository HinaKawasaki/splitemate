"""SplitMate 纯数据 API 服务（不注册任何 HTML 页面路由）。"""
from __future__ import annotations

import logging
import os

from app_split import make_api_app


api_app = make_api_app()


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    host = os.environ.get("SPLITEMATE_HOST", "127.0.0.1")
    port = int(os.environ.get("SPLITEMATE_PORT", "8010"))
    print(f"SplitMate API 已启动：http://{host}:{port}（仅 /api）")
    api_app.run(host=host, port=port, debug=False)

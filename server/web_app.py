"""SplitMate 页面 WebUI 服务（只注册 HTML 页面，不注册 /api）。"""
from __future__ import annotations

import logging
import os

from app_split import make_web_app


web_app = make_web_app()


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    host = os.environ.get("SPLITEMATE_HOST", "127.0.0.1")
    port = int(os.environ.get("SPLITEMATE_PORT", "8551"))
    print(f"SplitMate WebUI 页面已启动：http://{host}:{port}（无 /api）")
    web_app.run(host=host, port=port, debug=False)

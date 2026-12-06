"""客户端本地设置（目前只有服务器地址）持久化。

为什么不直接用 flet 的 SharedPreferences：
    flet 1.x 里它是异步控件，必须挂到 page 上、用 page.run_task 调用，
    对 demo 来说过重。这里先用一个 JSON 文件，桌面端够用。

打包成 APK 时注意：
    Android 上脚本所在目录通常不可写，会退化为「仅本次会话有效」，
    用户每次启动需要重填地址。真要长期保存应改用 SharedPreferences。
"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path


def _candidates() -> list[Path]:
    paths: list[Path] = []
    override = os.environ.get("SPLITEMATE_CLIENT_CONFIG")
    if override:
        paths.append(Path(override))
    try:
        paths.append(Path.home() / ".splitemate.json")
    except RuntimeError:
        pass
    paths.append(Path(tempfile.gettempdir()) / "splitemate-client.json")
    return paths


def load() -> dict:
    for path in _candidates():
        try:
            if path.is_file():
                return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
    return {}


def save(data: dict) -> bool:
    """写第一个可写的路径；全失败则返回 False（调用方继续用内存里的值）。"""
    payload = json.dumps(data, ensure_ascii=False, indent=2)
    for path in _candidates():
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(payload, encoding="utf-8")
            return True
        except OSError:
            continue
    return False

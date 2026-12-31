"""一键跑全部测试：自动起停服务端，全部使用临时数据库与临时标签目录。

运行：
    python3 tests/run_all.py
"""
from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TESTS = Path(__file__).resolve().parent
FONT_CANDIDATES = (
    "/usr/share/fonts/truetype/ubuntu/UbuntuMono-BI.ttf",
    str(ROOT / "assets" / "fonts" / "NotoSansCJK-Subset.otf"),
)
FONT_PATH = os.environ.get("SPLITEMATE_TEST_FONT") or next(
    (path for path in FONT_CANDIDATES if os.path.exists(path)), FONT_CANDIDATES[0]
)

CONFIG_TEMPLATE = """\
[server]
host = "127.0.0.1"
port = {port}
debug = false

[db]
path = "{db}"

[label]
dpi = 300
width_mm = 20.0
height_mm = 10.0
margin_x = 10
margin_y = 10
line_height = 30
font_path = "{font}"
font_size = 28
out_dir = "{labels}"

[client]
base_url = "http://127.0.0.1:{port}"
timeout_s = 10
"""


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def wait_health(base: str, process: subprocess.Popen, timeout: float = 30.0) -> bool:
    import requests

    deadline = time.time() + timeout
    while time.time() < deadline:
        if process.poll() is not None:
            return False
        try:
            if requests.get(f"{base}/api/health", timeout=1).status_code == 200:
                return True
        except Exception:  # noqa: BLE001 - 启动过程中连不上是正常的
            pass
        time.sleep(0.3)
    return False


def run_script(title: str, path: Path, env: dict) -> int:
    print(f"\n{'=' * 64}\n{title}\n{'=' * 64}", flush=True)
    completed = subprocess.run([sys.executable, str(path)], cwd=str(ROOT), env=env)
    return completed.returncode


def main() -> int:
    workdir = Path(tempfile.mkdtemp(prefix="splitemate-run-"))
    port = free_port()
    config_path = workdir / "config.toml"
    config_path.write_text(
        CONFIG_TEMPLATE.format(
            db=workdir / "test.db", labels=workdir / "labels", port=port, font=FONT_PATH
        ),
        encoding="utf-8",
    )
    base = f"http://127.0.0.1:{port}"
    env = dict(
        os.environ,
        SPLITEMATE_CONFIG=str(config_path),
        SPLITEMATE_PENDING_DIR=str(workdir / "pending"),
        SPLITEMATE_TEST_API=base,
        SPLITEMATE_API=base,
        PYTHONUNBUFFERED="1",
    )

    codes: dict[str, int] = {}
    server = None
    try:
        # 1. 核心逻辑不依赖服务端，先跑
        codes["核心逻辑"] = run_script("核心逻辑", TESTS / "test_core.py", env)

        # 2. 起服务端，跑接口与客户端
        server = subprocess.Popen(
            [sys.executable, str(ROOT / "server" / "app.py")],
            cwd=str(ROOT),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        if not wait_health(base, server):
            output = server.stdout.read() if server.stdout else ""
            print("服务端启动失败，日志：")
            print(output[-2000:])
            return 2

        codes["HTTP 接口"] = run_script("HTTP 接口", TESTS / "test_api.py", env)
        codes["客户端流程"] = run_script("客户端流程", TESTS / "test_client.py", env)
    finally:
        if server is not None:
            server.terminate()
            try:
                server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()
        shutil.rmtree(workdir, ignore_errors=True)

    print(f"\n{'=' * 64}\n汇总\n{'=' * 64}")
    for name, code in codes.items():
        print(f"  {name}: {'通过' if code == 0 else f'失败（exit {code}）'}")

    return 0 if all(code == 0 for code in codes.values()) else 1


if __name__ == "__main__":
    sys.exit(main())

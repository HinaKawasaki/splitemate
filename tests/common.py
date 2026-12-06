"""测试公共工具：路径引导、断言报告、临时数据库。"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SERVER_DIR = ROOT / "server"
CLIENT_DIR = ROOT / "client"


def bootstrap() -> None:
    """让测试能 import server/ 与 client/ 下的模块。"""
    for path in (str(SERVER_DIR), str(CLIENT_DIR)):
        if path not in sys.path:
            sys.path.insert(0, path)


class Reporter:
    """极简断言器：逐项打印，最后给退出码。"""

    def __init__(self, title: str) -> None:
        self.title = title
        self.passed = 0
        self.failed: list[str] = []

    def check(self, name: str, condition, detail: str = "") -> None:
        ok = bool(condition)
        if ok:
            self.passed += 1
        else:
            self.failed.append(name)
        line = f"[{'PASS' if ok else 'FAIL'}] {name}"
        if detail:
            line += f" -> {detail}"
        print(line)

    def summary(self) -> int:
        total = self.passed + len(self.failed)
        print()
        if self.failed:
            print(f"{self.title}：{len(self.failed)}/{total} 项失败 -> {self.failed}")
            return 1
        print(f"{self.title}：全部通过（{total} 项）")
        return 0


def temp_dir(prefix: str = "splitemate-test-") -> Path:
    return Path(tempfile.mkdtemp(prefix=prefix))


def api_base() -> str:
    """API 测试地址，由 run_all.py 通过环境变量传入。"""
    import os

    return os.environ.get("SPLITEMATE_TEST_API", "http://127.0.0.1:8010")

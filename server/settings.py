"""设备层配置加载（config.toml）。

分层原则见 docs/software_engineering_class/02-设计文档.md 第 4 节：
  * 设备层：打印机 DPI、标签尺寸、字体、输出目录、数据库路径 —— 读本文件的配置
  * 工艺层：接种密度、QC 阈值、批次编号模板 —— 存数据库 process_config 表

修改 config.toml 后无需重启服务：调用 reload_if_changed() 时按 mtime 自动重载。
重载失败会保留上一份可用配置，不会把服务搞挂。
"""
from __future__ import annotations

import copy
import logging
import os
import tomllib
from pathlib import Path

log = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config.toml"

# 缺项时的兜底值。注意这些是"能跑起来"的下限，不是实验室工艺值。
DEFAULTS: dict = {
    "server": {"host": "127.0.0.1", "port": 8010, "debug": False},
    "db": {"path": "splitemate.db"},
    "label": {
        "dpi": 300,
        "width_mm": 20.0,
        "height_mm": 10.0,
        "margin_x": 10,
        "margin_y": 10,
        "line_height": 30,
        "font_path": "",
        "font_size": 28,
        "out_dir": "output/labels",
    },
    "client": {"base_url": "http://127.0.0.1:8010", "timeout_s": 10},
}

VALID_DPI = (203, 300, 600)


class ConfigError(RuntimeError):
    """配置缺项或取值非法。"""


def _merge(base: dict, override: dict) -> dict:
    """递归合并，override 优先。"""
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            _merge(base[key], value)
        else:
            base[key] = value
    return base


class Settings:
    """config.toml 的内存视图，支持热重载。"""

    def __init__(self, path: str | os.PathLike | None = None) -> None:
        env_path = os.environ.get("SPLITEMATE_CONFIG")
        self.path = Path(path or env_path or DEFAULT_CONFIG_PATH)
        self._data: dict = {}
        self._mtime: float | None = None
        self.load()

    # ---------- 加载与校验 ----------

    def load(self) -> dict:
        raw: dict = {}
        if self.path.exists():
            try:
                raw = tomllib.loads(self.path.read_text(encoding="utf-8"))
            except tomllib.TOMLDecodeError as exc:
                raise ConfigError(f"无法解析 {self.path}：{exc}") from exc
        else:
            log.warning("配置文件不存在，使用内置默认值：%s", self.path)

        merged = _merge(copy.deepcopy(DEFAULTS), raw)
        self.validate(merged)

        # 校验通过后才替换，保证失败时旧配置仍然可用
        self._data = merged
        self._mtime = self.path.stat().st_mtime if self.path.exists() else None
        return self._data

    def reload_if_changed(self) -> bool:
        """按 mtime 判断是否需要重载，返回是否真的重载了。"""
        try:
            mtime = self.path.stat().st_mtime
        except (FileNotFoundError, OSError):
            return False
        if self._mtime is not None and mtime == self._mtime:
            return False
        try:
            self.load()
        except ConfigError as exc:
            log.error("配置重载失败，继续使用旧配置：%s", exc)
            return False
        log.info("配置已重载：%s", self.path)
        return True

    @staticmethod
    def validate(data: dict) -> None:
        label = data.get("label") or {}
        try:
            dpi = int(label.get("dpi", 0))
        except (TypeError, ValueError):
            raise ConfigError("label.dpi 必须是整数") from None
        if dpi not in VALID_DPI:
            raise ConfigError(f"label.dpi 只支持 {VALID_DPI}，当前为 {dpi}")

        for key in ("width_mm", "height_mm"):
            try:
                value = float(label.get(key, 0))
            except (TypeError, ValueError):
                raise ConfigError(f"label.{key} 必须是数字") from None
            if value <= 0:
                raise ConfigError(f"label.{key} 必须大于 0")

        try:
            if int(label.get("font_size", 0)) <= 0:
                raise ConfigError("label.font_size 必须大于 0")
        except (TypeError, ValueError):
            raise ConfigError("label.font_size 必须是整数") from None

        try:
            port = int((data.get("server") or {}).get("port", 0))
        except (TypeError, ValueError):
            raise ConfigError("server.port 必须是整数") from None
        if not 1 <= port <= 65535:
            raise ConfigError(f"server.port 超出范围：{port}")

        if not str((data.get("db") or {}).get("path", "")).strip():
            raise ConfigError("db.path 不能为空")

        font_path = str(label.get("font_path") or "")
        if font_path and not Path(font_path).exists():
            # 只警告不报错：换一台机器可能没有同一款字体，会退回内置字体
            log.warning("字体文件不存在，将退回内置字体：%s", font_path)

    # ---------- 取值 ----------

    def get(self, dotted: str, default=None):
        """按 'label.dpi' 这样的点分路径取值。"""
        node = self._data
        for part in dotted.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node

    @property
    def label(self) -> dict:
        return self._data["label"]

    @property
    def server(self) -> dict:
        return self._data["server"]

    @property
    def client(self) -> dict:
        return self._data["client"]

    @property
    def db_path(self) -> Path:
        path = Path(str(self._data["db"]["path"]))
        return path if path.is_absolute() else PROJECT_ROOT / path

    @property
    def label_out_dir(self) -> Path:
        """标签输出目录；相对路径以项目根目录为基准。"""
        path = Path(str(self._data["label"]["out_dir"]))
        return path if path.is_absolute() else PROJECT_ROOT / path

    def as_dict(self) -> dict:
        return copy.deepcopy(self._data)


_settings: Settings | None = None


def get_settings() -> Settings:
    """进程内单例。"""
    global _settings
    if _settings is None:
        _settings = Settings()
    return _settings


def reset_settings(path: str | os.PathLike | None = None) -> Settings:
    """重新创建单例（测试或切换配置文件时用）。"""
    global _settings
    _settings = Settings(path)
    return _settings

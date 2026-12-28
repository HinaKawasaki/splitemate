"""未通过校验的计数尝试：临时暂存（默认 /tmp，不写入正式库）。

为什么单独存：
    Error / Warning 的计数在 SplitMate 里默认不生成标签、不写 SQLite，
    但它们仍然是真实实验数据。跨计数实验做统计复核时，需要把同一父批次、
    同一计数日期的尝试放在一起；一旦复核成功，原始尝试会随正式记录固化，
    临时文件随后清理。

存储位置：
    默认 ``<tempdir>/splitemate-pending``（Linux 上就是 /tmp）。
    可用 ``SPLITEMATE_PENDING_DIR`` 覆盖（测试用）。
    每个会话一个 JSON 文件，文件名是 session_key 的 SHA-256，避免路径注入；
    目录权限 0700、文件权限 0600。默认 72 小时未更新的会话自动清理。
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
import os
import tempfile
import threading
import time
import uuid
from pathlib import Path

log = logging.getLogger(__name__)

MIN_ATTEMPTS = 3
MAX_ATTEMPTS = 20
DEFAULT_TTL_HOURS = 72
_LOCK = threading.RLock()


def _ttl_seconds() -> float:
    raw = os.environ.get("SPLITEMATE_PENDING_TTL_HOURS", str(DEFAULT_TTL_HOURS))
    try:
        hours = float(raw)
    except (TypeError, ValueError):
        hours = DEFAULT_TTL_HOURS
    return hours * 3600.0


def _directory() -> Path:
    override = os.environ.get("SPLITEMATE_PENDING_DIR")
    base = Path(override) if override else Path(tempfile.gettempdir()) / "splitemate-pending"
    base.mkdir(parents=True, exist_ok=True)
    try:
        base.chmod(0o700)
    except OSError:
        pass
    return base


def _now_iso() -> str:
    return dt.datetime.now().isoformat(timespec="seconds")


def session_key(
    parent_batch_id: str | None,
    count_date: str,
    *,
    cell_line: str = "",
    passage: int | str | None = None,
) -> str:
    """同一父批次、同一计数日期共享一个临时会话。

    父批次是「当前正在被计数的这批细胞」的 id。首次传代没有父批次时，
    退回到日期 + 细胞系 + 代次，避免多个首传混在一起。
    """
    batch = str(parent_batch_id or "").strip()
    date = str(count_date or "").strip()
    if batch:
        return f"{batch}|{date}"
    return f"__no_parent__|{date}|{cell_line}|{passage}"


def _filename(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest() + ".json"


def _path(key: str) -> Path:
    return _directory() / _filename(key)


def _read(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _write(path: Path, data: dict) -> None:
    """原子写入：先写同目录临时文件，再 replace，避免并发读到半个文件。"""
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, path)
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


def _cleanup_locked() -> None:
    """清理过期会话。TTL 设为 0 表示不自动清理（仅供调试）。"""
    ttl = _ttl_seconds()
    if ttl <= 0:
        return
    now = time.time()
    for path in _directory().glob("*.json"):
        try:
            modified = path.stat().st_mtime
            if now - modified > ttl:
                path.unlink(missing_ok=True)
        except OSError:
            continue


def _session_view(data: dict) -> dict:
    attempts = list(data.get("attempts") or [])
    return {
        "session_key": data.get("session_key", ""),
        "batch_id": data.get("batch_id", ""),
        "count_date": data.get("count_date", ""),
        "cell_line": data.get("cell_line", ""),
        "passage": data.get("passage"),
        "attempt_count": len(attempts),
        "review_ready": len(attempts) >= MIN_ATTEMPTS,
        "min_attempts": MIN_ATTEMPTS,
        "max_attempts": MAX_ATTEMPTS,
        "updated_at": data.get("updated_at", ""),
        "attempts": attempts,
    }


def add(
    key: str,
    *,
    batch_id: str,
    count_date: str,
    cell_line: str,
    passage,
    attempt: dict,
) -> dict:
    """追加一次未通过尝试，超过上限时淘汰最旧的一条。"""
    now = time.time()
    with _LOCK:
        _cleanup_locked()
        path = _path(key)
        data = _read(path)
        if not data:
            data = {
                "session_key": key,
                "batch_id": batch_id or "",
                "count_date": count_date or "",
                "cell_line": cell_line or "",
                "passage": passage,
                "attempts": [],
                "created_at": _now_iso(),
                "created_ts": now,
            }
        attempt = dict(attempt)
        attempt.setdefault("attempt_id", uuid.uuid4().hex)
        attempt.setdefault("stored_at", _now_iso())
        data["attempts"].append(attempt)
        data["attempts"] = data["attempts"][-MAX_ATTEMPTS:]
        data["updated_at"] = _now_iso()
        data["updated_ts"] = now
        # 最新尝试的元数据覆盖会话级信息（同一 key 下应当一致，但以最新为准）
        data["batch_id"] = batch_id or data.get("batch_id", "")
        data["count_date"] = count_date or data.get("count_date", "")
        data["cell_line"] = cell_line or data.get("cell_line", "")
        data["passage"] = passage if passage is not None else data.get("passage")
        _write(path, data)
        count = len(data["attempts"])
        return {
            "session_key": key,
            "attempt_id": attempt["attempt_id"],
            "count": count,
            "max_attempts": MAX_ATTEMPTS,
            "min_attempts": MIN_ATTEMPTS,
            "review_ready": count >= MIN_ATTEMPTS,
        }


def get_session(key: str) -> dict | None:
    if not str(key or "").strip():
        return None
    with _LOCK:
        _cleanup_locked()
        data = _read(_path(key))
        return _session_view(data) if data else None


def list_sessions() -> list[dict]:
    with _LOCK:
        _cleanup_locked()
        sessions = []
        for path in _directory().glob("*.json"):
            data = _read(path)
            if data and data.get("attempts"):
                sessions.append(_session_view(data))
        sessions.sort(key=lambda item: str(item.get("updated_at") or ""), reverse=True)
        return sessions


def remove_attempt(key: str, *, attempt_id: str | None = None, raw_counts=None) -> bool:
    """删除一条匹配的尝试；用于用户强制记录后不把它重复算进复核。"""
    with _LOCK:
        path = _path(key)
        data = _read(path)
        if not data:
            return False
        attempts = list(data.get("attempts") or [])
        removed = False
        for index in range(len(attempts) - 1, -1, -1):
            item = attempts[index]
            if attempt_id and item.get("attempt_id") != attempt_id:
                continue
            if raw_counts is not None and list(item.get("raw_counts") or []) != list(raw_counts):
                continue
            attempts.pop(index)
            removed = True
            break
        if not removed:
            return False
        if attempts:
            data["attempts"] = attempts
            data["updated_at"] = _now_iso()
            data["updated_ts"] = time.time()
            _write(path, data)
        else:
            path.unlink(missing_ok=True)
        return True


def clear(key: str) -> bool:
    if not str(key or "").strip():
        return False
    with _LOCK:
        path = _path(key)
        existed = path.exists()
        path.unlink(missing_ok=True)
        return existed

"""Web 看板只读查询的轻量级 DB-mtime 缓存（零脏读、线程安全）。

单人本机 SQLite 场景下，将 (db_path, db_mtime_ns, db_size, wal_mtime_ns, wal_size)
作为缓存键的一部分：只要数据库有任何写入（包括 WAL 模式未 checkpoint 的写），
键立刻变化，无需手工失效即可保证零脏读。
"""
from __future__ import annotations

import os
import threading
from collections.abc import Callable
from typing import Any, TypeVar

from ..config import DB_PATH, INPUT_DIR

T = TypeVar("T")

_LOCK = threading.Lock()
_STORE: dict[tuple[Any, ...], Any] = {}
_MAX_ENTRIES = 128


def _stat_pair(path: str) -> tuple[int, int]:
    try:
        st = os.stat(path)
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return (0, 0)


def db_sig(db_path: str | None = None) -> tuple[str, int, int, int, int]:
    """返回 SQLite 主文件与 ``-wal`` 的联合签名。"""
    p = os.path.realpath(db_path or DB_PATH)
    m1, s1 = _stat_pair(p)
    m2, s2 = _stat_pair(p + "-wal")
    return (p, m1, s1, m2, s2)


def dir_md_sig(input_dir: str | None = None) -> tuple[str, int, int]:
    """返回复盘目录中 ``.md`` 文件数量与最大 mtime 签名。"""
    d = os.path.realpath(input_dir or INPUT_DIR)
    cnt = 0
    max_ns = 0
    try:
        with os.scandir(d) as it:
            for entry in it:
                if entry.name.endswith(".md") and entry.is_file():
                    cnt += 1
                    ns = entry.stat().st_mtime_ns
                    if ns > max_ns:
                        max_ns = ns
    except OSError:
        pass
    return (d, cnt, max_ns)


def cached_read(key: tuple[Any, ...], loader: Callable[[], T]) -> T:
    """命中缓存直接返回，否则计算并缓存（超容量时清空重来）。"""
    with _LOCK:
        if key in _STORE:
            return _STORE[key]
    val = loader()
    with _LOCK:
        if len(_STORE) >= _MAX_ENTRIES:
            _STORE.clear()
        _STORE[key] = val
    return val


def clear_cache() -> None:
    """显式清空读缓存（写操作后兜底调用）。"""
    with _LOCK:
        _STORE.clear()

"""扫描 ``local/import/``：哈希去重、嗅探解析器、失败搬入 ``failed/``。

识别成功的文件作为 ``ImportCandidate`` 留给 ``import_apply``（P4.5）确认写入；
写入成功后再由 apply 侧搬入 ``processed/``。本模块：

- 重复哈希（``import_log.status=ok``）→ skip
- 无法识别 → 移入 ``failed/`` + ``.error.txt`` + log failed
- 半写入（短间隔内 size 变化）→ 延后
- 权限错误 → 记录错误，不崩溃
"""
from __future__ import annotations

import hashlib
import os
import shutil
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..integrations.importers.base import Importer, ImportErrorInfo
from ..integrations.importers.registry import ImporterRegistry, default_registry

STABLE_CHECKS = 2
STABLE_WAIT_S = 0.15


@dataclass(frozen=True)
class ImportCandidate:
    path: Path
    file_hash: str
    importer: Importer


@dataclass
class ScanResult:
    candidates: list[ImportCandidate] = field(default_factory=list)
    skipped: list[dict[str, str]] = field(default_factory=list)
    failed: list[dict[str, str]] = field(default_factory=list)
    deferred: list[dict[str, str]] = field(default_factory=list)


def ensure_import_tree(root: Path | str) -> Path:
    """确保 import / processed / failed 目录存在。"""
    r = Path(root)
    (r / "processed").mkdir(parents=True, exist_ok=True)
    (r / "failed").mkdir(parents=True, exist_ok=True)
    return r


def file_sha256(path: Path | str, chunk: int = 65536) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(chunk), b""):
            h.update(block)
    return h.hexdigest()


def _is_stable(path: Path, *, checks: int = STABLE_CHECKS, wait_s: float = STABLE_WAIT_S) -> bool:
    try:
        size = path.stat().st_size
    except OSError:
        return False
    for _ in range(max(1, checks - 1)):
        time.sleep(wait_s)
        try:
            if path.stat().st_size != size:
                return False
        except OSError:
            return False
    return True


def _list_pending(root: Path) -> list[Path]:
    skip_dirs = {"processed", "failed"}
    out: list[Path] = []
    if not root.is_dir():
        return out
    for name in sorted(os.listdir(root)):
        if name in skip_dirs or name.startswith("."):
            continue
        p = root / name
        if p.is_file():
            out.append(p)
    return out


def move_to_failed(path: Path, root: Path, message: str) -> Path:
    """移入 failed/ 并写 ``.error.txt``；返回目标路径。"""
    failed_dir = root / "failed"
    failed_dir.mkdir(parents=True, exist_ok=True)
    dest = _unique_dest(failed_dir / path.name)
    shutil.move(str(path), str(dest))
    err_path = Path(str(dest) + ".error.txt")
    err_path.write_text(message.strip() + "\n", encoding="utf-8")
    return dest


def move_to_processed(path: Path, root: Path) -> Path:
    processed = root / "processed"
    processed.mkdir(parents=True, exist_ok=True)
    dest = _unique_dest(processed / path.name)
    shutil.move(str(path), str(dest))
    return dest


def _unique_dest(dest: Path) -> Path:
    if not dest.exists():
        return dest
    stem, suf = dest.stem, dest.suffix
    for i in range(1, 1000):
        cand = dest.with_name(f"{stem}__{i}{suf}")
        if not cand.exists():
            return cand
    return dest.with_name(f"{stem}__{int(time.time())}{suf}")


def scan_import_dir(
    root: Path | str,
    *,
    conn: Any | None = None,
    registry: ImporterRegistry | None = None,
    is_imported: Callable[[Any, str], bool] | None = None,
    log_import: Callable[..., None] | None = None,
    check_stable: bool = True,
) -> ScanResult:
    """单次扫描。``conn`` 可选：提供则查/写 ``import_log``。"""
    from ..storage import source_repo as sr

    root_p = ensure_import_tree(root)
    reg = registry or default_registry()
    # 确保内置解析器已加载
    try:
        from ..integrations.importers import generic_json as _gj  # noqa: F401
        from ..integrations.importers import health_connect_csv as _hc  # noqa: F401
    except ImportError:
        pass

    imported_fn = is_imported or sr.is_file_imported
    log_fn = log_import or sr.log_import
    result = ScanResult()

    for path in _list_pending(root_p):
        try:
            if check_stable and not _is_stable(path):
                result.deferred.append({"path": str(path), "reason": "size_changing"})
                continue
            digest = file_sha256(path)
            if conn is not None and imported_fn(conn, digest):
                result.skipped.append({
                    "path": str(path), "hash": digest, "reason": "duplicate_hash",
                })
                try:
                    log_fn(
                        conn, file_hash=digest, file_name=path.name,
                        importer="-", status="skipped", record_count=0,
                        error="duplicate_hash",
                    )
                except Exception:
                    pass
                continue

            imp, err = reg.sniff_or_error(path)
            if imp is None:
                info = err or ImportErrorInfo(
                    path=str(path), code="unrecognized", message="无法识别",
                )
                try:
                    dest = move_to_failed(path, root_p, info.message)
                    result.failed.append({
                        "path": str(path), "dest": str(dest),
                        "code": info.code, "message": info.message,
                    })
                    if conn is not None:
                        log_fn(
                            conn, file_hash=digest, file_name=path.name,
                            importer="-", status="failed", error=info.message,
                        )
                except OSError as e:
                    result.failed.append({
                        "path": str(path), "code": "move_failed",
                        "message": str(e),
                    })
                continue

            result.candidates.append(ImportCandidate(
                path=path, file_hash=digest, importer=imp,
            ))
        except OSError as e:
            result.failed.append({
                "path": str(path), "code": "os_error", "message": str(e),
            })
            continue

    if conn is not None:
        try:
            conn.commit()
        except Exception:
            pass
    return result


def watch_import_dir(
    root: Path | str,
    *,
    interval_s: float = 5.0,
    once: Callable[[ScanResult], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
    **scan_kw: Any,
) -> None:
    """标准库轮询；``should_stop`` 返回真时结束。"""
    stop = should_stop or (lambda: False)
    while not stop():
        result = scan_import_dir(root, **scan_kw)
        if once:
            once(result)
        time.sleep(max(0.2, float(interval_s)))

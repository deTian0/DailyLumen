"""学习路径课程体系写操作（LP-N1）：单元勾选 / ⟲ 受控写回。

写 ``02-课程体系.md`` 前备份；写后用 ``parse_curriculum`` 回读校验，失败回滚。
直写入口 ``toggle_path_unit``（支持 ``dry_run``）；同时登记 WriteFlow 动作
``path_toggle``（plan/confirm + sha 过期校验，对齐 review_md）。
"""
from __future__ import annotations

import datetime as _dt
import os
import shutil
from typing import Any

from ..queries import QueryError
from .base import WRITE_LOCK, TokenStore, plan_out, register, sha_file


def _backup_curriculum(path: str, backup_dir: str | None) -> str:
    from ...config import LOCAL_DIR

    d = backup_dir or os.path.join(LOCAL_DIR, "backups", "web")
    os.makedirs(d, exist_ok=True)
    stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    base = os.path.basename(path)
    dst = os.path.join(d, f"{stamp}-{base}")
    try:
        shutil.copy2(path, dst)
    except OSError as e:
        raise QueryError(500, "backup_failed", "课程体系备份失败，已中止写入") from e
    return dst


def _line_diff(before: str, after: str, line: int) -> dict[str, Any]:
    return {"line": line, "before": before, "after": after}


def _toggle_path_unit_unlocked(
    key: str,
    module_id: str,
    unit_id: str,
    *,
    done: bool | None = None,
    redo: bool | None = None,
    dry_run: bool = True,
    paths_dir: str | None = None,
    backup_dir: str | None = None,
) -> dict[str, Any]:
    """实际读写；调用方负责串行锁（避免与 confirm 的 WRITE_LOCK 重入死锁）。"""
    from ...core.curriculum import parse_curriculum, toggle_unit_line
    from ...pipeline.paths import load_path

    needle = str(key or "").strip()
    if not needle:
        raise QueryError(422, "invalid_param", "path key 不能为空")
    item = load_path(needle, root=paths_dir)
    if item is None:
        raise QueryError(404, "not_found", f"找不到学习路径：{needle}")
    cpath = item.get("curriculum_path") or ""
    if not cpath or not os.path.isfile(cpath):
        raise QueryError(404, "not_found", f"找不到课程体系文件：{needle}")

    try:
        with open(cpath, encoding="utf-8") as f:
            text = f.read()
    except OSError as e:
        raise QueryError(500, "read_failed", "读取课程体系失败") from e

    new_text, info = toggle_unit_line(
        text, module_id, unit_id, done=done, redo=redo
    )
    if not info.get("ok"):
        raise QueryError(
            404,
            "not_found",
            f"模块 {module_id} 下找不到单元 {unit_id}",
        )

    out: dict[str, Any] = {
        "ok": True,
        "key": item.get("key") or needle,
        "module_id": info["module_id"],
        "unit_id": info["unit_id"],
        "changed": bool(info["changed"]),
        "done": info["done"],
        "redo": info["redo"],
        "line": info["line"],
        "before": info["before"],
        "after": info["after"],
        "diff": _line_diff(info["before"], info["after"], info["line"]),
        "dry_run": bool(dry_run),
        "curriculum_path": cpath,
        "written": False,
        "backup": None,
    }
    if dry_run or not info["changed"]:
        return out

    backup = _backup_curriculum(cpath, backup_dir)
    out["backup"] = backup

    def _restore() -> None:
        try:
            shutil.copy2(backup, cpath)
        except OSError:
            pass

    try:
        with open(cpath, "wb") as f:
            # 保持未改行的原始换行字节；toggle_unit_line 已按行保留 nl
            f.write(new_text.encode("utf-8"))
        with open(cpath, encoding="utf-8") as f:
            got = f.read()
        cur = parse_curriculum(got)
        found = None
        for mod in cur.get("modules") or []:
            if mod.get("id") != info["module_id"]:
                continue
            for u in mod.get("units") or []:
                if u.get("id") == info["unit_id"]:
                    found = u
                    break
        if found is None:
            raise QueryError(500, "readback_failed", "写后回读找不到目标单元")
        if bool(found.get("done")) != bool(info["done"]):
            raise QueryError(500, "readback_failed", "写后回读 done 状态不一致")
        if bool(found.get("redo")) != bool(info["redo"]):
            raise QueryError(500, "readback_failed", "写后回读 redo 状态不一致")
    except QueryError:
        _restore()
        raise
    except OSError as e:
        _restore()
        raise QueryError(500, "write_failed", "写入课程体系失败，已尝试回滚") from e
    out["written"] = True
    out["dry_run"] = False
    return out


def toggle_path_unit(
    key: str,
    module_id: str,
    unit_id: str,
    *,
    done: bool | None = None,
    redo: bool | None = None,
    dry_run: bool = True,
    paths_dir: str | None = None,
    backup_dir: str | None = None,
) -> dict[str, Any]:
    """按 path 主键勾选单元；``dry_run=True`` 只预览行级 diff，不写盘。"""
    if dry_run:
        return _toggle_path_unit_unlocked(
            key,
            module_id,
            unit_id,
            done=done,
            redo=redo,
            dry_run=True,
            paths_dir=paths_dir,
            backup_dir=backup_dir,
        )
    with WRITE_LOCK:
        return _toggle_path_unit_unlocked(
            key,
            module_id,
            unit_id,
            done=done,
            redo=redo,
            dry_run=False,
            paths_dir=paths_dir,
            backup_dir=backup_dir,
        )


def plan_path_toggle(
    tokens: TokenStore,
    key: str,
    module_id: str,
    unit_id: str,
    *,
    done: bool | None = None,
    redo: bool | None = None,
    paths_dir: str | None = None,
) -> dict[str, Any]:
    """WriteFlow 预览：dry_run 行级 diff + 冻结 md sha；零写盘。"""
    preview = toggle_path_unit(
        key,
        module_id,
        unit_id,
        done=done,
        redo=redo,
        dry_run=True,
        paths_dir=paths_dir,
    )
    cpath = preview["curriculum_path"]
    cli = (
        f"# path toggle {preview['key']} {module_id}/{unit_id}"
        f" done={done!s} redo={redo!s}"
    )
    payload = {
        "date": _dt.date.today().isoformat(),
        "key": preview["key"],
        "module_id": module_id,
        "unit_id": unit_id,
        "done": done,
        "redo": redo,
        "md": cpath,
        "md_sha": sha_file(cpath),
        "paths_dir": paths_dir,
    }
    return plan_out(
        tokens,
        "path_toggle",
        payload,
        preview={
            "key": preview["key"],
            "module_id": module_id,
            "unit_id": unit_id,
            "changed": preview["changed"],
            "done": preview["done"],
            "redo": preview["redo"],
            "diff": preview["diff"],
            "writes": "curriculum_md",
            "does_not": ["reviews.db", "learning_logs"],
        },
        cli=cli,
    )


def _check_unchanged(p: dict[str, Any]) -> None:
    path = p.get("md") or ""
    if not os.path.isfile(path) or sha_file(path) != p.get("md_sha"):
        raise QueryError(
            409,
            "stale_plan",
            "课程体系在预览后被改动，请重新预览再确认",
        )


@register("path_toggle", needs=("backup_dir",))
def _apply_path_toggle(
    p: dict[str, Any], *, backup_dir: str | None
) -> dict[str, Any]:
    # confirm() 已持 WRITE_LOCK，这里走 unlocked 实现
    _check_unchanged(p)
    res = _toggle_path_unit_unlocked(
        p["key"],
        p["module_id"],
        p["unit_id"],
        done=p.get("done"),
        redo=p.get("redo"),
        dry_run=False,
        paths_dir=p.get("paths_dir"),
        backup_dir=backup_dir,
    )
    return {
        "written": bool(res.get("written")),
        "changed": bool(res.get("changed")),
        "backup": os.path.basename(res["backup"]) if res.get("backup") else None,
        "done": res.get("done"),
        "redo": res.get("redo"),
        "diff": res.get("diff"),
        "db_changed": False,
    }

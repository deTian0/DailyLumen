"""CLI ``import``：扫描 local/import → 预览 → ``--yes`` 写入。"""
from __future__ import annotations

import json
import sys
from typing import Any

from ..config import DB_PATH, IMPORT_DIR, IMPORT_POLL_SECONDS
from ..storage.db import init_db
from . import import_apply as ia
from . import import_dir as idir

USAGE = (
    "import [--dir DIR] [--yes] [--dry-run] [--watch] [--json] [--db PATH]\n"
    "  扫描导入目录：默认预览；--yes 确认写入 md + data_sources；"
    "无法识别的文件移入 failed/。"
)


def _parse(argv: list[str]) -> dict[str, Any]:
    root = IMPORT_DIR
    yes = dry_run = watch = as_json = False
    db_path = DB_PATH
    i = 0
    while i < len(argv):
        a = argv[i]
        if a in ("-h", "--help"):
            raise SystemExit(USAGE)
        if a == "--dir":
            if i + 1 >= len(argv):
                raise ValueError("--dir 需要路径")
            root = argv[i + 1]
            i += 2
            continue
        if a.startswith("--dir="):
            root = a.split("=", 1)[1]
            i += 1
            continue
        if a == "--db":
            if i + 1 >= len(argv):
                raise ValueError("--db 需要路径")
            db_path = argv[i + 1]
            i += 2
            continue
        if a == "--yes":
            yes = True
        elif a == "--dry-run":
            dry_run = True
        elif a == "--watch":
            watch = True
        elif a == "--json":
            as_json = True
        else:
            raise ValueError(f"未知参数: {a}\n{USAGE}")
        i += 1
    if yes and dry_run:
        raise ValueError("--yes 与 --dry-run 互斥")
    return {
        "dir": root, "yes": yes and not dry_run, "dry_run": dry_run or not yes,
        "watch": watch, "json": as_json, "db": db_path,
    }


def _run_once(opts: dict[str, Any]) -> dict[str, Any]:
    conn = init_db(opts["db"]) if opts["db"] else None
    try:
        # 确保解析器登记
        from ..integrations.importers import generic_json as _  # noqa: F401
        from ..integrations.importers import health_connect_csv as _2  # noqa: F401

        scan = idir.scan_import_dir(opts["dir"], conn=conn, check_stable=True)
        applied = []
        previews = []
        for cand in scan.candidates:
            try:
                out = ia.apply_import(
                    cand,
                    yes=bool(opts["yes"]),
                    conn=conn,
                    import_root=opts["dir"] if opts["yes"] else None,
                )
                previews.append(out["preview"])
                if out.get("applied"):
                    applied.append(out)
            except Exception as e:
                previews.append({
                    "file_name": cand.path.name,
                    "error": str(e),
                    "can_apply": False,
                })
                if opts["yes"]:
                    try:
                        idir.move_to_failed(cand.path, idir.ensure_import_tree(opts["dir"]), str(e))
                    except OSError:
                        pass
        return {
            "scan": {
                "candidates": len(scan.candidates),
                "skipped": scan.skipped,
                "failed": scan.failed,
                "deferred": scan.deferred,
            },
            "previews": previews,
            "applied": applied,
            "yes": bool(opts["yes"]),
        }
    finally:
        if conn is not None:
            conn.close()


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if any(a in ("-h", "--help") for a in argv):
        print(f"用法: python -m review_tool {USAGE}")
        return 0
    try:
        opts = _parse(argv)
    except ValueError as e:
        print(f"参数错误: {e}", file=sys.stderr)
        return 2

    if opts["watch"]:
        print(f"[watch] {opts['dir']} 每 {IMPORT_POLL_SECONDS}s … Ctrl+C 结束")

        def once(result: Any) -> None:
            # watch 模式每轮完整跑预览/写入
            summary = _run_once(opts)
            if opts["json"]:
                print(json.dumps(summary, ensure_ascii=False))
            else:
                _print_human(summary)

        try:
            idir.watch_import_dir(
                opts["dir"],
                interval_s=IMPORT_POLL_SECONDS,
                once=lambda _r: once(_r),
                conn=None,
                check_stable=True,
            )
        except KeyboardInterrupt:
            print("\n已停止 watch")
            return 0
        return 0

    summary = _run_once(opts)
    if opts["json"]:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        _print_human(summary)
    return 0


def _print_human(summary: dict[str, Any]) -> None:
    sc = summary["scan"]
    print(
        f"扫描: 候选 {sc['candidates']} · 跳过 {len(sc['skipped'])} · "
        f"失败 {len(sc['failed'])} · 延后 {len(sc['deferred'])}"
    )
    for f in sc["failed"]:
        print(f"  failed: {f.get('path')} — {f.get('message')}")
    for p in summary["previews"]:
        if "error" in p:
            print(f"  ! {p.get('file_name')}: {p['error']}")
            continue
        print(
            f"  {p.get('file_name')}: level={p.get('level')} "
            f"added={len(p.get('added') or [])} "
            f"conflicts={len(p.get('conflicts') or [])} "
            f"can_apply={p.get('can_apply')}"
        )
    if summary.get("yes"):
        print(f"已确认写入 {len(summary.get('applied') or [])} 个文件")
    else:
        print("预览模式（加 --yes 才写入）")


if __name__ == "__main__":
    raise SystemExit(main())

"""导入文件写操作：plan 预览 + confirm 写入（P4.6）。"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from ..queries import QueryError
from .base import TokenStore, plan_out, register


def plan_import_files(
    tokens: TokenStore,
    *,
    import_dir: str | None = None,
    db_path: str | None = None,
) -> dict[str, Any]:
    """扫描导入目录并生成预览（不写 md）。"""
    from ...config import DB_PATH, IMPORT_DIR
    from ...pipeline import import_apply as ia
    from ...pipeline import import_dir as idir
    from ...storage.db import init_db

    root = import_dir or IMPORT_DIR
    path = db_path or DB_PATH
    if not Path(path).is_file():
        raise QueryError(503, "db_missing", "数据库尚未建立")
    conn = init_db(path)
    try:
        from ...integrations.importers import generic_json as _  # noqa: F401
        from ...integrations.importers import health_connect_csv as _2  # noqa: F401

        scan = idir.scan_import_dir(root, conn=conn, check_stable=False)
        items = []
        payload_cands = []
        for cand in scan.candidates:
            pv = ia.preview_import(cand, conn=conn)
            items.append(pv.as_dict())
            payload_cands.append({
                "path": str(cand.path),
                "file_hash": cand.file_hash,
                "importer": cand.importer.name,
            })
        preview = {
            "dir": root,
            "items": items,
            "skipped": scan.skipped,
            "failed": scan.failed,
            "deferred": scan.deferred,
        }
        return plan_out(
            tokens,
            "import_files",
            {"date": None, "dir": root, "db": path, "candidates": payload_cands},
            preview=preview,
            cli=f"python -m review_tool import --dir {root} --yes",
        )
    finally:
        conn.close()


@register("import_files", needs=("db_path",))
def _apply_import_files(p: dict[str, Any], *, db_path: str | None = None) -> dict[str, Any]:
    from ...integrations.importers.registry import default_registry
    from ...pipeline import import_apply as ia
    from ...pipeline.import_dir import ImportCandidate, file_sha256
    from ...storage.db import init_db

    root = p["dir"]
    path = db_path or p.get("db")
    conn = init_db(path)
    reg = default_registry()
    from ...integrations.importers import generic_json as _  # noqa: F401
    from ...integrations.importers import health_connect_csv as _2  # noqa: F401

    applied = []
    try:
        for c in p.get("candidates") or []:
            fp = Path(c["path"])
            if not fp.is_file():
                continue
            imp = reg.get(c["importer"]) or reg.sniff(fp)
            cand = ImportCandidate(
                path=fp,
                file_hash=c.get("file_hash") or file_sha256(fp),
                importer=imp,
            )
            out = ia.apply_import(
                cand, yes=True, conn=conn, import_root=root,
            )
            applied.append({
                "file": fp.name,
                "written_days": out.get("written_days"),
                "processed_path": out.get("processed_path"),
            })
    finally:
        conn.close()
    return {"written": len(applied), "applied": applied}

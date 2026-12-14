"""数据库 Schema 规范化迁移 CLI（B2）。

用法::

    python -m review_tool migrate [--dry-run] [--db PATH] [--backup-dir DIR] [--verbose]
"""
from __future__ import annotations

import sys

from ..config import BACKUP_DIR, DB_PATH
from ..storage.migrations import run_migrations

USAGE = "migrate [--dry-run] [--db PATH] [--backup-dir DIR] [--verbose]"


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if any(a in ("-h", "--help") for a in argv):
        print(f"用法: python -m review_tool {USAGE}")
        print("执行有序 Schema 迁移（升级前自动备份、事务执行、升级后 integrity_check 与 foreign_key_check）。")
        return 0
    dry_run = False
    verbose = False
    db_path = DB_PATH
    backup_dir = BACKUP_DIR
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--dry-run":
            dry_run = True
        elif a in ("--verbose", "-v"):
            verbose = True
        elif a == "--db" and i + 1 < len(argv):
            db_path, i = argv[i + 1], i + 1
        elif a == "--backup-dir" and i + 1 < len(argv):
            backup_dir, i = argv[i + 1], i + 1
        else:
            print(f"参数错误: 未知或缺少参数值的选项 {a}", file=sys.stderr)
            return 2
        i += 1

    res = run_migrations(db_path, dry_run=dry_run, backup_dir=backup_dir, verbose=verbose)
    if dry_run:
        pend = res["pending"]
        print(f"[dry-run] 当前 schema v{res['current_version']} → 目标 v{res['target_version']}，待执行 {len(pend)} 项迁移")
        for m in pend:
            print(f"  - v{m['version']:02d} {m['name']}: {m['description']}")
        if res["would_backup"]:
            print("  （实际执行前将自动创建 SQLite 在线备份）")
        return 0

    if res["backup_path"]:
        print(f"迁移前备份: {res['backup_path']}")
    print(
        f"迁移完成: v{res['version_before']} → v{res['version_after']}"
        f"（schema_version 已登记 {res['recorded_count']} 条；"
        f"integrity={res['integrity_check']}；fk_issues={len(res['foreign_key_issues'])}）"
    )
    return 0

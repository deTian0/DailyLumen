"""数据库手动备份与恢复 CLI（B1）。

用法::

    python -m review_tool backup [--db PATH] [--out DIR] [--source LABEL] [--keep-recent N] [--list]
    python -m review_tool restore <backup.db> [--db PATH] [--backup-dir DIR] --yes
"""
from __future__ import annotations

import os
import sys

from ..config import BACKUP_DIR, BACKUP_KEEP_RECENT, DB_PATH
from ..storage.db import (
    list_backups,
    restore_database,
    snapshot_database,
    verify_integrity,
)

BACKUP_USAGE = "backup [--db PATH] [--out DIR] [--source LABEL] [--keep-recent N] [--list]"
RESTORE_USAGE = "restore <backup.db> [--db PATH] [--backup-dir DIR] --yes"


def main_backup(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if any(a in ("-h", "--help") for a in argv):
        print(f"用法: python -m review_tool {BACKUP_USAGE}")
        print("手动创建 SQLite 在线备份快照到 local/backups/ 并按保留策略清理旧备份。")
        return 0
    db_path = DB_PATH
    out_dir = BACKUP_DIR
    source = "manual"
    keep_recent = BACKUP_KEEP_RECENT
    do_list = False
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--list":
            do_list = True
        elif a == "--db" and i + 1 < len(argv):
            db_path, i = argv[i + 1], i + 1
        elif a == "--out" and i + 1 < len(argv):
            out_dir, i = argv[i + 1], i + 1
        elif a == "--source" and i + 1 < len(argv):
            source, i = argv[i + 1], i + 1
        elif a == "--keep-recent" and i + 1 < len(argv):
            try:
                keep_recent = int(argv[i + 1])
            except ValueError:
                print(f"参数错误: --keep-recent 需要整数，收到 {argv[i + 1]}", file=sys.stderr)
                return 2
            i += 1
        else:
            print(f"参数错误: 未知或缺少参数值的选项 {a}", file=sys.stderr)
            return 2
        i += 1

    if do_list:
        items = list_backups(out_dir)
        if not items:
            print(f"备份目录为空: {out_dir}")
            return 0
        print(f"备份列表 ({len(items)} 份，目录 {out_dir}):")
        for it in items:
            print(f"  {it['timestamp']}  {int(it['size']) // 1024:>5d} KB  {it['name']}")
        return 0

    if not os.path.isfile(db_path):
        print(f"数据库不存在: {db_path}", file=sys.stderr)
        return 1
    dst = snapshot_database(db_path, source=source, backup_dir=out_dir, keep_recent=keep_recent)
    if not dst:
        print(f"数据库为空，跳过备份: {db_path}", file=sys.stderr)
        return 1
    total = len(list_backups(out_dir))
    print(f"已备份: {dst}（当前保留 {total} 份）")
    return 0


def main_restore(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if any(a in ("-h", "--help") for a in argv):
        print(f"用法: python -m review_tool {RESTORE_USAGE}")
        print("从指定备份文件恢复数据库（恢复前先自动备份当前库；必须加 --yes 确认）。")
        return 0
    backup_file = ""
    db_path = DB_PATH
    backup_dir = BACKUP_DIR
    yes = False
    i = 0
    while i < len(argv):
        a = argv[i]
        if a in ("--yes", "--confirm", "-y"):
            yes = True
        elif a == "--db" and i + 1 < len(argv):
            db_path, i = argv[i + 1], i + 1
        elif a == "--backup-dir" and i + 1 < len(argv):
            backup_dir, i = argv[i + 1], i + 1
        elif a.startswith("-"):
            print(f"参数错误: 未知选项 {a}", file=sys.stderr)
            return 2
        elif not backup_file:
            backup_file = a
        else:
            print(f"参数错误: 多余位置参数 {a}", file=sys.stderr)
            return 2
        i += 1

    if not backup_file:
        print(f"用法: python -m review_tool {RESTORE_USAGE}", file=sys.stderr)
        return 2
    ok, detail = verify_integrity(backup_file)
    if not ok:
        print(f"备份文件无效: {backup_file}（{detail}）", file=sys.stderr)
        return 1
    if not yes:
        print(f"[预览] 将从 {os.path.abspath(backup_file)} 恢复到 {os.path.abspath(db_path)}")
        print("备份完整性校验: ok；恢复前将自动备份当前库。")
        print("请追加 --yes 确认执行恢复。", file=sys.stderr)
        return 2
    res = restore_database(backup_file, db_path, backup_dir=backup_dir)
    if res["pre_restore_backup"]:
        print(f"恢复前安全备份: {res['pre_restore_backup']}")
    print(f"已恢复: {res['target']}（integrity={res['integrity']}）")
    return 0

"""数据库手动备份与恢复 CLI（B1 + P9.3 可选加密）。

用法::

    python -m review_tool backup [--db PATH] [--out DIR] [--source LABEL] [--keep-recent N] [--list]
                                 [--encrypt] [--passphrase-env VAR]
    python -m review_tool restore <backup.db|.db.enc> [--db PATH] [--backup-dir DIR] --yes
                                 [--passphrase-env VAR]
"""
from __future__ import annotations

import getpass
import os
import sys
import tempfile

from ..config import BACKUP_DIR, BACKUP_KEEP_RECENT, DB_PATH
from ..storage.db import (
    list_backups,
    restore_database,
    snapshot_database,
    verify_integrity,
)

BACKUP_USAGE = (
    "backup [--db PATH] [--out DIR] [--source LABEL] [--keep-recent N] [--list] "
    "[--encrypt] [--passphrase-env VAR]"
)
RESTORE_USAGE = (
    "restore <backup.db|.db.enc> [--db PATH] [--backup-dir DIR] --yes "
    "[--passphrase-env VAR]"
)


def _read_passphrase(env_name: str | None) -> str:
    if env_name:
        val = os.environ.get(env_name, "")
        if not val:
            raise ValueError(f"环境变量 {env_name} 为空；口令不落盘，请导出后重试")
        return val
    if not sys.stdin.isatty():
        raise ValueError("非交互环境请用 --passphrase-env 提供口令（口令不写进命令行参数）")
    a = getpass.getpass("备份口令: ")
    b = getpass.getpass("再输一次: ")
    if a != b:
        raise ValueError("两次口令不一致")
    if not a:
        raise ValueError("口令不能为空")
    return a


def _read_passphrase_once(env_name: str | None) -> str:
    if env_name:
        val = os.environ.get(env_name, "")
        if not val:
            raise ValueError(f"环境变量 {env_name} 为空；口令不落盘，请导出后重试")
        return val
    if not sys.stdin.isatty():
        raise ValueError("非交互环境请用 --passphrase-env 提供口令（口令不写进命令行参数）")
    a = getpass.getpass("解密口令: ")
    if not a:
        raise ValueError("口令不能为空")
    return a


def main_backup(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if any(a in ("-h", "--help") for a in argv):
        print(f"用法: python -m review_tool {BACKUP_USAGE}")
        print("手动创建 SQLite 在线备份快照到 local/backups/ 并按保留策略清理旧备份。")
        print("可选 --encrypt（需 cryptography extra）；口令经 --passphrase-env 或交互输入，不落盘。")
        return 0
    db_path = DB_PATH
    out_dir = BACKUP_DIR
    source = "manual"
    keep_recent = BACKUP_KEEP_RECENT
    do_list = False
    do_encrypt = False
    passphrase_env: str | None = None
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--list":
            do_list = True
        elif a == "--encrypt":
            do_encrypt = True
        elif a == "--passphrase-env" and i + 1 < len(argv):
            passphrase_env, i = argv[i + 1], i + 1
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
        # 也列 .db.enc
        enc = []
        if os.path.isdir(out_dir):
            for n in sorted(os.listdir(out_dir), reverse=True):
                if n.endswith(".db.enc"):
                    p = os.path.join(out_dir, n)
                    enc.append({"name": n, "path": p, "size": os.path.getsize(p), "timestamp": n})
        if not items and not enc:
            print(f"备份目录为空: {out_dir}")
            return 0
        print(f"备份列表 ({len(items)} 份明文 + {len(enc)} 份加密，目录 {out_dir}):")
        for it in items:
            print(f"  {it['timestamp']}  {int(it['size']) // 1024:>5d} KB  {it['name']}")
        for it in enc:
            print(f"  enc                 {int(it['size']) // 1024:>5d} KB  {it['name']}")
        return 0

    if not os.path.isfile(db_path):
        print(f"数据库不存在: {db_path}", file=sys.stderr)
        return 1
    dst = snapshot_database(db_path, source=source, backup_dir=out_dir, keep_recent=keep_recent)
    if not dst:
        print(f"数据库为空，跳过备份: {db_path}", file=sys.stderr)
        return 1
    if do_encrypt:
        try:
            from ..storage.backup_crypto import CryptoUnavailable, encrypt_file

            pw = _read_passphrase(passphrase_env)
            enc_path = dst + ".enc"
            encrypt_file(dst, enc_path, pw)
            os.remove(dst)
            dst = enc_path
            print(f"已加密备份: {dst}（明文快照已删除；口令未落盘）")
        except (CryptoUnavailable, ValueError, OSError) as e:
            print(f"加密失败: {e}", file=sys.stderr)
            return 1
    else:
        total = len(list_backups(out_dir))
        print(f"已备份: {dst}（当前保留 {total} 份）")
        return 0
    return 0


def main_restore(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if any(a in ("-h", "--help") for a in argv):
        print(f"用法: python -m review_tool {RESTORE_USAGE}")
        print("从指定备份文件恢复数据库（恢复前先自动备份当前库；必须加 --yes 确认）。")
        print("若备份为 .db.enc / 魔数头加密文件，将交互或经 --passphrase-env 解密到临时明文再恢复。")
        return 0
    backup_file = ""
    db_path = DB_PATH
    backup_dir = BACKUP_DIR
    yes = False
    passphrase_env: str | None = None
    i = 0
    while i < len(argv):
        a = argv[i]
        if a in ("--yes", "--confirm", "-y"):
            yes = True
        elif a == "--passphrase-env" and i + 1 < len(argv):
            passphrase_env, i = argv[i + 1], i + 1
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

    plain_path = backup_file
    tmp_plain: str | None = None
    try:
        from ..storage.backup_crypto import CryptoUnavailable, decrypt_file, is_encrypted_file

        need_dec = backup_file.endswith(".enc") or is_encrypted_file(backup_file)
        if need_dec:
            try:
                pw = _read_passphrase_once(passphrase_env)
            except ValueError as e:
                print(str(e), file=sys.stderr)
                return 2
            fd, tmp_plain = tempfile.mkstemp(suffix=".db", prefix="dl-restore-")
            os.close(fd)
            try:
                decrypt_file(backup_file, tmp_plain, pw)
            except (CryptoUnavailable, ValueError, OSError) as e:
                print(f"解密失败: {e}", file=sys.stderr)
                return 1
            plain_path = tmp_plain
    except ImportError:
        pass

    ok, detail = verify_integrity(plain_path)
    if not ok:
        print(f"备份文件无效: {backup_file}（{detail}）", file=sys.stderr)
        if tmp_plain and os.path.isfile(tmp_plain):
            os.remove(tmp_plain)
        return 1
    if not yes:
        print(f"[预览] 将从 {os.path.abspath(backup_file)} 恢复到 {os.path.abspath(db_path)}")
        print("备份完整性校验: ok；恢复前将自动备份当前库。")
        print("请追加 --yes 确认执行恢复。", file=sys.stderr)
        if tmp_plain and os.path.isfile(tmp_plain):
            os.remove(tmp_plain)
        return 2
    try:
        res = restore_database(plain_path, db_path, backup_dir=backup_dir)
    finally:
        if tmp_plain and os.path.isfile(tmp_plain):
            os.remove(tmp_plain)
    if res["pre_restore_backup"]:
        print(f"恢复前安全备份: {res['pre_restore_backup']}")
    print(f"已恢复: {res['target']}（integrity={res['integrity']}）")
    return 0

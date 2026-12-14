"""D3: 每日复盘定时提醒 CLI（检查当日复盘是否已入库，未提交则发送 Windows 通知）。

用法::

    python -m review_tool remind [--date YYYY-MM-DD] [--force] [--dry-run]
"""
from __future__ import annotations

import datetime
import os
import subprocess
import sys
from typing import Any

from ..config import DB_PATH, REMIND_RULES
from ..storage.db import fetch_by_date, open_readonly_db

USAGE = "remind [--date YYYY-MM-DD] [--force] [--dry-run] [--db PATH]"


def check_review_submitted(db_path: str, day: str) -> bool:
    """检查指定日是否已写入 ``daily_reviews``。库不存在返回 False。"""
    if not os.path.isfile(db_path):
        return False
    with open_readonly_db(db_path) as conn:
        return fetch_by_date(conn, day) is not None


def send_windows_toast(title: str, message: str) -> bool:
    """尝试调用 PowerShell 发送 Windows 系统通知（失败时降级返回 False）。"""
    ps_script = (
        "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null;"
        "$xml = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent("
        "[Windows.UI.Notifications.ToastTemplateType]::ToastText02);"
        "$nodes = $xml.GetElementsByTagName('text');"
        f"$nodes.Item(0).AppendChild($xml.CreateTextNode('{title}')) | Out-Null;"
        f"$nodes.Item(1).AppendChild($xml.CreateTextNode('{message}')) | Out-Null;"
        "$toast = [Windows.UI.Notifications.ToastNotification]::new($xml);"
        "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('DailyLumen').Show($toast)"
    )
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_script],
            capture_output=True, text=True, timeout=8, check=False,
        )
        return r.returncode == 0
    except Exception:
        return False


def run_remind(
    *,
    day: str | None = None,
    now_hhmm: str | None = None,
    force: bool = False,
    dry_run: bool = False,
    db_path: str | None = None,
    notifier=None,
    rules: dict[str, Any] | None = None,
) -> dict[str, Any]:
    cfg = rules or REMIND_RULES
    target_day = day or datetime.date.today().isoformat()
    cur_hm = now_hhmm or datetime.datetime.now().strftime("%H:%M")
    target_hm = str(cfg.get("time") or "21:30")

    if not cfg.get("enabled", True) and not force:
        return {"status": "disabled", "day": target_day, "notified": False}
    if check_review_submitted(db_path or DB_PATH, target_day):
        return {"status": "already_submitted", "day": target_day, "notified": False}
    if not force and cur_hm < target_hm:
        return {"status": "before_time", "day": target_day, "target_time": target_hm, "notified": False}

    title = "DailyLumen 复盘提醒"
    msg = f"{target_day} 今日复盘尚未入库，记得用 `day-help` 或 `quick-entry` 完成记录。"
    if dry_run:
        return {"status": "dry_run", "day": target_day, "title": title, "message": msg, "notified": False}

    fn = notifier or send_windows_toast
    ok = bool(fn(title, msg))
    return {"status": "notified" if ok else "notify_failed", "day": target_day, "notified": ok, "message": msg}


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if any(a in ("-h", "--help") for a in argv):
        print(f"用法: python -m review_tool {USAGE}")
        print("检查当日复盘是否已提交；未提交且到点时发送 Windows 通知（可配合任务计划程序）。")
        return 0
    day: str | None = None
    force = "--force" in argv
    dry_run = "--dry-run" in argv
    db_path: str | None = None
    i = 0
    while i < len(argv):
        a = argv[i]
        if a in ("--force", "--dry-run"):
            pass
        elif a == "--date" and i + 1 < len(argv):
            day, i = argv[i + 1], i + 1
        elif a == "--db" and i + 1 < len(argv):
            db_path, i = argv[i + 1], i + 1
        else:
            print(f"参数错误: 未知选项 {a}", file=sys.stderr)
            return 2
        i += 1
    res = run_remind(day=day, force=force, dry_run=dry_run, db_path=db_path)
    print(f"[{res['status']}] day={res['day']} notified={res['notified']}")
    return 0

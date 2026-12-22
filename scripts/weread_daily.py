"""微信读书当日/指定日阅读素材拉取（只读，供 WorkBuddy 与夜间复盘调用）。

凭据读取优先级：
1. 仓库根目录 ``local/.env`` 中的 ``WEREAD_API_KEY``（已被 gitignore）
2. 系统环境变量 ``WEREAD_API_KEY``

用法：
    python scripts/weread_daily.py                # 拉取今日（东八区）
    python scripts/weread_daily.py 2026-12-20     # 拉取指定日期
    python scripts/weread_daily.py --json         # JSON 输出
"""
from __future__ import annotations

import argparse
import datetime
import io
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

API_URL = "https://i.weread.qq.com/api/agent/gateway"
SKILL_VERSION = "1.0.7"
TZ_CN = datetime.timezone(datetime.timedelta(hours=8))
REPO_ROOT = Path(__file__).resolve().parent.parent
LOCAL_ENV_PATH = REPO_ROOT / "local" / ".env"


def load_api_key() -> str:
    """优先从 local/.env 读取 WEREAD_API_KEY，其次回退系统环境变量。"""
    if LOCAL_ENV_PATH.exists():
        for raw in LOCAL_ENV_PATH.read_text(encoding="utf-8-sig").splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("WEREAD_API_KEY="):
                val = line.split("=", 1)[1].strip().strip('"').strip("'")
                if val:
                    return val
    return os.environ.get("WEREAD_API_KEY", "").strip()


def call_gateway(api_name: str, api_key: str, **params) -> dict:
    body = {"api_name": api_name, "skill_version": SKILL_VERSION}
    body.update(params)
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        API_URL,
        data=data,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "User-Agent": "DailyLumen-WeRead/1.0",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fmt_duration(seconds: int | None) -> str:
    sec = max(0, int(seconds or 0))
    hours = sec // 3600
    minutes = (sec % 3600) // 60
    if hours > 0:
        return f"{hours}小时{minutes}分钟"
    if minutes > 0:
        return f"{minutes}分钟"
    return f"{sec}秒" if sec > 0 else "0分钟"


def ts_to_day(ts: int | str | None) -> str:
    if not ts:
        return ""
    return datetime.datetime.fromtimestamp(int(ts), TZ_CN).strftime("%Y-%m-%d")


def fetch_daily_summary(target_day: str, api_key: str) -> dict:
    dt = datetime.datetime.strptime(target_day, "%Y-%m-%d").replace(tzinfo=TZ_CN)
    base_ts = int(dt.timestamp())

    monthly = call_gateway("/readdata/detail", api_key, mode="monthly", baseTime=base_ts)
    if monthly.get("errcode", 0) != 0:
        raise RuntimeError(f"readdata 接口错误: {monthly}")

    read_times = monthly.get("readTimes") or {}
    day_seconds = 0
    for k, v in read_times.items():
        if ts_to_day(k) == target_day:
            day_seconds += int(v or 0)

    shelf = call_gateway("/shelf/sync", api_key)
    if shelf.get("errcode", 0) != 0:
        raise RuntimeError(f"shelf 接口错误: {shelf}")

    books = shelf.get("books") or []
    books_on_day = []
    recent_books = []
    for b in sorted(books, key=lambda x: x.get("readUpdateTime") or 0, reverse=True):
        rday = ts_to_day(b.get("readUpdateTime"))
        entry = {
            "title": b.get("title") or "",
            "author": b.get("author") or "",
            "last_read_day": rday,
            "finished": bool(b.get("finishReading") == 1),
        }
        if rday == target_day:
            books_on_day.append(entry)
        if len(recent_books) < 3 and rday:
            recent_books.append(entry)

    return {
        "date": target_day,
        "day_seconds": day_seconds,
        "day_duration": fmt_duration(day_seconds),
        "day_hours": round(day_seconds / 3600, 2),
        "month_read_days": int(monthly.get("readDays") or 0),
        "month_total_seconds": int(monthly.get("totalReadTime") or 0),
        "month_total_duration": fmt_duration(monthly.get("totalReadTime")),
        "books_on_day": books_on_day,
        "recent_books": recent_books,
    }


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "buffer"):
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

    parser = argparse.ArgumentParser(description="拉取微信读书指定日期的阅读素材（只读）")
    parser.add_argument(
        "date",
        nargs="?",
        default=datetime.datetime.now(TZ_CN).strftime("%Y-%m-%d"),
        help="目标日期 YYYY-MM-DD（默认今日东八区）",
    )
    parser.add_argument("--json", action="store_true", help="以 JSON 格式输出")
    args = parser.parse_args(argv)

    api_key = load_api_key()
    if not api_key:
        print("未找到 WEREAD_API_KEY（请先在 local/.env 配置 WEREAD_API_KEY=...）", file=sys.stderr)
        return 2

    try:
        summary = fetch_daily_summary(args.date, api_key)
    except (urllib.error.URLError, RuntimeError, ValueError) as exc:
        print(f"微信读书数据拉取失败: {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0

    print(f"## 微信读书素材 · {summary['date']}")
    print(f"- 当日阅读时长：{summary['day_duration']}（约 {summary['day_hours']}h）")
    if summary["books_on_day"]:
        titles = "、".join(f"《{b['title']}》" for b in summary["books_on_day"])
        print(f"- 当日活跃书目：{titles}")
    elif summary["recent_books"]:
        titles = "、".join(
            f"《{b['title']}》({b['last_read_day']})" for b in summary["recent_books"][:2]
        )
        print(f"- 当日无更新书目（近期在读：{titles}）")
    print(
        f"- 本月累计：{summary['month_read_days']} 天 / {summary['month_total_duration']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

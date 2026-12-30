"""从历史复盘 md 的「七、AI 评价」回填 app 时长到 app_usage（partial）。

口径：这些数字来自「应用使用限制」页，按应用独立累计，合计可能大于当日总屏；
一律标 ``is_partial=1`` / ``source_kind=manual``，只作相对排序与趋势，不参与占比。

用法：
    python scripts/backfill_app_usage_from_md.py --dry-run
    python scripts/backfill_app_usage_from_md.py --db local/reviews.db --apply
"""
from __future__ import annotations

import argparse
import glob
import os
import re
import sqlite3
import sys
from collections import defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from review_tool.core.app_category import categorize  # noqa: E402
from review_tool.pipeline.app_categories import load_app_category_mapping  # noqa: E402
from review_tool.storage.app_usage_repo import replace_app_usage  # noqa: E402

# 白名单避免把「睡眠 7h35m」「每天砍 1h」等非应用时长误当应用明细
WHITELIST = (
    "抖音极速版", "番茄小说", "三角洲行动", "王者荣耀", "微信读书",
    "哔哩哔哩", "网易云音乐", "小红书", "抖音", "微信", "王者",
    "番茄", "三角洲", "QQ", "B站", "快手", "知乎", "微博",
    "支付宝", "淘宝", "京东", "网易云", "美团", "拼多多",
    "闲鱼", "高德", "百度", "X", "贴吧", "豆瓣", "斗鱼",
    "虎牙", "Safari", "Chrome",
)
ALIAS = {"王者": "王者荣耀", "番茄": "番茄小说", "三角洲": "三角洲行动"}
PAT = re.compile(
    r"(?P<app>" + "|".join(sorted(WHITELIST, key=len, reverse=True))
    + r")[\u4e00-\u9fff]{0,4}\s*(?P<h>\d{1,2})h(?:(?P<m>\d{1,2})m?)?"
)
CONTEXT_KEYS = ("屏幕", "应用明细", "明细里", "明细")


def extract_rows(md_dir: str) -> dict[str, list[dict[str, object]]]:
    """返回 {date: [{app_name, minutes, category, is_partial}]}。"""
    mapping = load_app_category_mapping()
    by_day: dict[str, dict[str, float]] = defaultdict(dict)
    pattern = os.path.join(md_dir, "**", "*.md")
    for path in sorted(glob.glob(pattern, recursive=True)):
        day = os.path.basename(path)[:-3]
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
            continue
        with open(path, encoding="utf-8") as f:
            text = f.read()
        seg = text.split("## 七、AI 评价与建议")
        if len(seg) < 2:
            continue
        body = seg[1].split("## 附录")[0]
        for line in body.splitlines():
            if not any(k in line for k in CONTEXT_KEYS):
                continue
            for m in PAT.finditer(line):
                name = ALIAS.get(m.group("app"), m.group("app"))
                mins = int(m.group("h")) * 60 + int(m.group("m") or 0)
                # 同日同 app 多次提及取最大值，避免重复行
                by_day[day][name] = max(by_day[day].get(name, 0), mins)
    return {
        day: [
            {
                "app_name": name,
                "minutes": float(mins),
                "category": categorize(name, mapping),
                "is_partial": True,
            }
            for name, mins in sorted(apps.items(), key=lambda kv: -kv[1])
        ]
        for day, apps in sorted(by_day.items())
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--md-dir", default=os.path.join(ROOT, "local", "每日复盘", "复盘"))
    ap.add_argument("--db", default=os.path.join(ROOT, "local", "reviews.db"))
    ap.add_argument("--apply", action="store_true", help="真正写库；默认仅 dry-run")
    ap.add_argument("--dry-run", action="store_true", help="仅预览，不写库（默认行为）")
    args = ap.parse_args()

    data = extract_rows(args.md_dir)
    total_rows = sum(len(rows) for rows in data.values())
    print(f"解析到 {len(data)} 天 / {total_rows} 条 app 时长（partial）")
    if not args.apply:
        for day, rows in list(data.items())[:5]:
            print(" ", day, ", ".join(f"{r['app_name']} {r['minutes']:.0f}m" for r in rows))
        print("dry-run：未写库，加 --apply 执行")
        return 0

    conn = sqlite3.connect(args.db)
    try:
        inserted = skipped = 0
        for day, rows in data.items():
            complete = conn.execute(
                "SELECT 1 FROM app_usage WHERE date=? AND is_partial=0 LIMIT 1",
                (day,),
            ).fetchone()
            if complete:
                skipped += len(rows)
                continue
            res = replace_app_usage(conn, day, rows, "manual")
            inserted += int(res["inserted"])
        conn.commit()
        print(f"回填完成：inserted={inserted} skipped_complete={skipped}")
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

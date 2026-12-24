"""J3：近 N 天卡点主题（关键词频 + 桶标签）。规则/统计；可选 LLM 润色走统一接入层。"""
from __future__ import annotations

import json
import re
import sys
from collections import Counter
from datetime import date, datetime, timedelta
from typing import Any

from ..config import PROFILE, PROMISE_BUCKETS
from ..core.levers import parse_bedtime_minutes
from ..storage.db import get_conn

_TOKEN_RE = re.compile(r"[一-鿿]{2,}|[A-Za-z]{3,}")
_WD_NAMES = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")


def _window(end: str, days: int) -> tuple[str, str]:
    end_d = datetime.strptime(end, "%Y-%m-%d").date()
    start_d = end_d - timedelta(days=days - 1)
    return start_d.isoformat(), end


def _load_texts(conn, start: str, end: str) -> list[str]:
    texts: list[str] = []
    for r in conn.execute(
        "SELECT date, summary, raw_path FROM daily_reviews "
        "WHERE date>=? AND date<=? ORDER BY date",
        (start, end),
    ):
        day, summary, raw_path = str(r[0]), r[1], r[2]
        chunk = []
        if summary:
            chunk.append(str(summary))
        if raw_path:
            try:
                from pathlib import Path

                p = Path(str(raw_path))
                if p.is_file():
                    chunk.append(p.read_text(encoding="utf-8"))
            except OSError:
                pass
        if chunk:
            texts.append("\n".join(chunk))
        else:
            texts.append(day)
    return texts


def collect_themes(
    conn,
    *,
    days: int = 90,
    end: str | None = None,
    top_n: int = 8,
) -> dict[str, Any]:
    end = end or date.today().isoformat()
    start, end = _window(end, days)
    texts = _load_texts(conn, start, end)
    blob = "\n".join(texts)
    tokens = _TOKEN_RE.findall(blob)
    # 过滤极常见无信息词
    stop = {"今天", "明天", "昨天", "这个", "一个", "没有", "已经", "可以", "还是", "自己"}
    freq = Counter(t for t in tokens if t not in stop)

    bucket_hits: list[dict[str, Any]] = []
    for b in PROMISE_BUCKETS:
        kws = list(b.get("keywords") or [])
        hits = sum(blob.count(k) for k in kws)
        if hits <= 0:
            continue
        bucket_hits.append({
            "key": b["key"],
            "label": b["label"],
            "hits": hits,
            "sample_keywords": [k for k in kws if k in blob][:5],
        })
    bucket_hits.sort(key=lambda x: -x["hits"])

    free = [
        {"token": tok, "count": cnt}
        for tok, cnt in freq.most_common(top_n)
    ]
    return {
        "start": start,
        "end": end,
        "days": days,
        "docs": len(texts),
        "buckets": bucket_hits[:top_n],
        "keywords": free,
        "note": "规则统计卡点；相关≠因果；LLM 润色可选且走统一接入层。",
    }


def _table_exists(conn, table: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (table,),
    ).fetchone()
    return row is not None


def collect_patterns(
    conn,
    *,
    days: int = 90,
    end: str | None = None,
) -> dict[str, Any]:
    """A4：历史卡点场景诊断（星期分布 + 低状态/违约日条件共现率）。"""
    end = end or date.today().isoformat()
    start, end = _window(end, days)

    rows = conn.execute(
        "SELECT date, system_score, energy, bedtime, phone_h, exercise_min, protein_g "
        "FROM daily_reviews WHERE date>=? AND date<=? ORDER BY date",
        (start, end),
    ).fetchall()

    protein_target = PROFILE.get("macro_targets", {}).get("protein_g")
    low_state_dates: set[str] = set()
    by_date: dict[str, dict[str, Any]] = {}
    wd_total = [0] * 7
    wd_low = [0] * 7
    wd_missed = [0] * 7

    for r in rows:
        d_str = str(r[0])
        sys_score = float(r[1]) if r[1] is not None else None
        energy = str(r[2] or "").strip()
        bed_rel = parse_bedtime_minutes(r[3])
        phone_h = float(r[4]) if r[4] is not None else None
        ex_min = float(r[5]) if r[5] is not None else None
        prot_g = float(r[6]) if r[6] is not None else None

        wd = date.fromisoformat(d_str).weekday()
        wd_total[wd] += 1
        is_low = (sys_score is not None and sys_score < 6.0) or energy == "低"
        if is_low:
            low_state_dates.add(d_str)
            wd_low[wd] += 1

        by_date[d_str] = {
            "bed_late": bed_rel is not None and bed_rel > -30,  # 晚于 23:30（相对 00:00 为 -30）
            "screen_high": phone_h is not None and phone_h > 4.0,
            "no_exercise": ex_min is not None and ex_min <= 0,
            "protein_gap": (
                protein_target is not None
                and prot_g is not None
                and prot_g < float(protein_target) * 0.8
            ),
        }

    # 若存在 promises 表，尝试统计未兑现日期（若无 status 列则跳过违约计数）
    missed_dates: set[str] = set()
    if _table_exists(conn, "promises"):
        try:
            from .promises import collect as collect_promises

            pr = collect_promises(conn, start=start, end=end)
            for it in pr.get("items") or []:
                if it.get("status") == "missed" and it.get("date"):
                    d_str = str(it["date"])
                    missed_dates.add(d_str)
                    if len(d_str) == 10:
                        wd_missed[date.fromisoformat(d_str).weekday()] += 1
        except Exception:
            pass

    target_dates = sorted(low_state_dates | missed_dates)
    weekday_dist: list[dict[str, Any]] = []
    for wd in range(7):
        tot = wd_total[wd]
        low_c = wd_low[wd]
        miss_c = wd_missed[wd]
        rate = round(low_c / tot * 100, 1) if tot > 0 else 0.0
        weekday_dist.append({
            "weekday": wd,
            "label": _WD_NAMES[wd],
            "total_days": tot,
            "low_state_days": low_c,
            "missed_promises": miss_c,
            "low_state_rate_pct": rate,
        })

    cond_meta = (
        ("bed_late", "23:30 后入睡"),
        ("screen_high", "屏幕 > 4h"),
        ("no_exercise", "当日无运动"),
        ("protein_gap", "蛋白缺口 > 20%"),
    )
    cooccur: list[dict[str, Any]] = []
    eval_dates = [d for d in target_dates if d in by_date]
    denom = len(eval_dates)
    for key, label in cond_meta:
        hit = sum(1 for d in eval_dates if by_date[d][key])
        pct = round(hit / denom * 100, 1) if denom > 0 else 0.0
        cooccur.append({
            "key": key,
            "label": label,
            "count": hit,
            "total": denom,
            "rate_pct": pct,
        })
    cooccur.sort(key=lambda x: (-x["rate_pct"], -x["count"]))

    top_wds = sorted(
        [w for w in weekday_dist if (w["low_state_days"] + w["missed_promises"]) > 0],
        key=lambda x: (-(x["low_state_days"] + x["missed_promises"]), -x["low_state_rate_pct"]),
    )[:2]
    top_cond = cooccur[0] if cooccur and cooccur[0]["count"] > 0 else None

    parts: list[str] = []
    if top_wds:
        wd_txt = "/".join(w["label"] for w in top_wds)
        parts.append(f"低状态/违约多发于 {wd_txt}")
    if top_cond and top_cond["rate_pct"] > 0:
        parts.append(f"{top_cond['rate_pct']:.0f}% 伴随「{top_cond['label']}」")
    summary_line = "，".join(parts) if parts else "近窗暂无明显的低状态/违约集中场景"

    return {
        "start": start,
        "end": end,
        "days": int(days),
        "total_days": len(rows),
        "low_state_days": len(low_state_dates),
        "missed_promise_days": len(missed_dates),
        "target_days": denom,
        "weekday_dist": weekday_dist,
        "cooccurrence": cooccur,
        "summary_line": summary_line,
        "note": "场景共现为描述性统计，不代表因果。",
    }


def polish_themes_with_llm(data: dict[str, Any], *, provider=None) -> str | None:
    """可选润色：需要注入已构建的 LLMProvider；失败返回 None。"""
    if provider is None:
        return None
    from ..integrations.llm.base import LLMRequest

    bullets = []
    for b in data.get("buckets") or []:
        bullets.append(f"- {b['label']}: {b['hits']} 次关键词命中")
    for k in data.get("keywords") or []:
        bullets.append(f"- 词「{k['token']}」×{k['count']}")
    prompt = (
        "请用不超过 5 条中文短句概括近窗反复出现的卡点（勿编造未给出的事实）：\n"
        + "\n".join(bullets)
    )
    try:
        resp = provider.complete(
            LLMRequest(messages=(
                {"role": "user", "content": prompt},
            )),
        )
        return getattr(resp, "text", None) or str(resp)
    except Exception:
        return None


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if any(a in ("-h", "--help") for a in argv):
        print("用法: python -m review_tool themes [--patterns] [--days N] [--end YYYY-MM-DD] [--json] [--polish]")
        return 0
    as_json = "--json" in argv
    polish = "--polish" in argv
    patterns = "--patterns" in argv
    days = 90
    end: str | None = None
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--days" and i + 1 < len(argv):
            days = int(argv[i + 1])
            i += 1
        elif a == "--end" and i + 1 < len(argv):
            end = argv[i + 1]
            i += 1
        elif a in ("--json", "--polish", "--patterns"):
            pass
        elif a.startswith("-"):
            print(f"未知选项: {a}", file=sys.stderr)
            return 2
        i += 1
    conn = get_conn()
    try:
        if patterns:
            pat = collect_patterns(conn, days=days, end=end)
            if as_json:
                print(json.dumps(pat, ensure_ascii=False, indent=2))
            else:
                print(f"卡点场景诊断 {pat['start']}→{pat['end']}（低状态 {pat['low_state_days']} 天 / 违约 {pat['missed_promise_days']} 天）")
                print(f"摘要：{pat['summary_line']}")
                print("星期分布：")
                for w in pat["weekday_dist"]:
                    print(
                        f"  {w['label']}: 低状态 {w['low_state_days']}/{w['total_days']} "
                        f"({w['low_state_rate_pct']}%) · 违约 {w['missed_promises']}"
                    )
                print("条件共现率：")
                for c in pat["cooccurrence"]:
                    print(f"  - {c['label']}: {c['count']}/{c['total']} ({c['rate_pct']}%)")
                print(pat["note"])
            return 0
        data = collect_themes(conn, days=days, end=end)
    finally:
        conn.close()
    polished = None
    if polish:
        try:
            from ..integrations.llm.factory import ProviderConfig, build_provider

            provider = build_provider(
                ProviderConfig(confirm_payload=False),
            )
            polished = polish_themes_with_llm(data, provider=provider)
        except Exception:
            polished = None
        if polished:
            data = {**data, "polish": polished}
    if as_json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        print(f"主题卡点 {data['start']}→{data['end']} · {data['docs']} 篇")
        for b in data["buckets"]:
            print(f"- [{b['label']}] hits={b['hits']} · {', '.join(b['sample_keywords'])}")
        for k in data["keywords"]:
            print(f"  · {k['token']} ×{k['count']}")
        if polished:
            print("—— LLM 润色 ——")
            print(polished)
        print(data["note"])
    return 0

"""J3：近 N 天卡点主题（关键词频 + 桶标签）。规则/统计；可选 LLM 润色走统一接入层。"""
from __future__ import annotations

import json
import re
import sys
from collections import Counter
from datetime import date, datetime, timedelta
from typing import Any

from ..config import PROMISE_BUCKETS
from ..storage.db import get_conn

_TOKEN_RE = re.compile(r"[一-鿿]{2,}|[A-Za-z]{3,}")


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
        print("用法: python -m review_tool themes [--days N] [--end YYYY-MM-DD] [--json] [--polish]")
        return 0
    as_json = "--json" in argv
    polish = "--polish" in argv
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
        elif a in ("--json", "--polish"):
            pass
        elif a.startswith("-"):
            print(f"未知选项: {a}", file=sys.stderr)
            return 2
        i += 1
    conn = get_conn()
    try:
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

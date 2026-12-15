"""CLI / 报告层：全文检索（J2）。

索引在 ``local/search.db``（FTS5）。中文短词可能需 ``--rebuild`` 后靠 LIKE 回退命中。
相关≠语义向量。
"""
from __future__ import annotations

import json
import sys
from typing import Any

from ..config import SEARCH_DB_PATH
from ..storage import search_index as si
from ..storage.db import open_search_db

_TOKENIZER_LABEL = ("unicode" + "61") + " (+ LIKE fallback)"


def run_search(
    query: str,
    *,
    date_from: str | None = None,
    date_to: str | None = None,
    limit: int = 50,
    search_db_path: str | None = None,
) -> dict[str, Any]:
    path = search_db_path or SEARCH_DB_PATH
    conn = open_search_db(path)
    try:
        hits = si.search(
            conn, query, date_from=date_from, date_to=date_to, limit=limit,
        )
    finally:
        conn.close()
    return {
        "query": query,
        "from": date_from,
        "to": date_to,
        "hits": hits,
        "count": len(hits),
        "index": path,
        "tokenizer": _TOKENIZER_LABEL,
    }


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or any(a in ("-h", "--help") for a in argv):
        print("用法: python -m review_tool search --rebuild")
        print("      python -m review_tool search <关键词> [--from D] [--to D] [--json]")
        return 0
    if argv[0] == "--rebuild":
        from ..pipeline.search_index import rebuild_search_index

        info = rebuild_search_index()
        print(f"已重建检索库: {info['path']} · {info['docs']} 篇")
        return 0

    as_json = False
    date_from = date_to = None
    limit = 50
    terms: list[str] = []
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--json":
            as_json = True
        elif a == "--from" and i + 1 < len(argv):
            date_from = argv[i + 1]
            i += 1
        elif a == "--to" and i + 1 < len(argv):
            date_to = argv[i + 1]
            i += 1
        elif a == "--limit" and i + 1 < len(argv):
            limit = int(argv[i + 1])
            i += 1
        elif a.startswith("-"):
            print(f"未知选项: {a}", file=sys.stderr)
            return 2
        else:
            terms.append(a)
        i += 1
    q = " ".join(terms).strip()
    if not q:
        print("请提供关键词", file=sys.stderr)
        return 2
    data = run_search(q, date_from=date_from, date_to=date_to, limit=limit)
    if as_json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        print(f"检索 «{q}» · {data['count']} 条 · {data['tokenizer']}")
        for h in data["hits"]:
            print(f"- {h['date']}  {h['title']}")
            if h.get("snippet"):
                print(f"  {h['snippet']}")
    return 0

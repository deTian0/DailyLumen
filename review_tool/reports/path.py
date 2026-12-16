"""学习路径 CLI：list / show / next / check / new / sync-weread / quiz / review-draft / stats / cards。

用法:
    python -m review_tool path list [--json]
    python -m review_tool path show <key> [--json]
    python -m review_tool path next [<key>] [--n 3] [--json]
    python -m review_tool path check [<key>] [--json]
    python -m review_tool path new <label> --key <key> [--json]
    python -m review_tool path sync-weread <key> [--apply] [--json]
    python -m review_tool path quiz <key> --month YYYY-MM [--preview|--apply] [--yes-send] [--provider MODE]
    python -m review_tool path review-draft <key> [--preview|--apply] [--yes-send] [--provider MODE]
    python -m review_tool path stats <key> [--json]
    python -m review_tool path cards sync [<key>] [--json]
    python -m review_tool path cards due [<key>] [--json]
    python -m review_tool path cards review [<key>] [--limit 5] [--json]

进度权威 = ``02-课程体系.md``；不进四维、不催不告警。
卡片正文权威 = ``笔记/*.md`` ``## 卡片``；复习状态归 DB（LP-N2）。
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from typing import Any

from ..config import LEARNING_TOPICS
from ..core.curriculum import (
    catalog_entry,
    estimation_coefficient,
    next_units,
    pace,
    validate_curriculum,
)
from ..pipeline.paths import load_path, load_path_docs, load_paths, scaffold_path


def _as_of(raw: str | None) -> str:
    return raw or date.today().isoformat()


def _static_keys() -> set[str]:
    return {str(t.get("key") or "").strip() for t in (LEARNING_TOPICS or []) if t.get("key")}


def _path_summary(item: dict, as_of: str) -> dict:
    cur = item.get("curriculum") or {
        "meta": item.get("meta") or {},
        "modules": item.get("modules") or [],
        "warnings": item.get("warnings") or [],
    }
    prog = item.get("progress") or {}
    pace_info = pace(cur, as_of)
    nxt = next_units(cur, n=1)
    return {
        "key": item.get("key"),
        "label": (item.get("meta") or {}).get("label") or item.get("key"),
        "status": (item.get("meta") or {}).get("status") or "active",
        "dir": item.get("dir"),
        "progress": prog,
        "pace": pace_info,
        "next": nxt[0] if nxt else None,
        "warnings": list(item.get("warnings") or []),
    }


def collect_list(*, root: str | None = None, as_of: str | None = None) -> dict:
    day = _as_of(as_of)
    items = [_path_summary(p, day) for p in load_paths(root)]
    return {"as_of": day, "paths": items, "count": len(items)}


def collect_show(key: str, *, root: str | None = None, as_of: str | None = None) -> dict | None:
    item = load_path(key, root=root)
    if item is None:
        return None
    day = _as_of(as_of)
    summary = _path_summary(item, day)
    modules = []
    for m in item.get("modules") or []:
        units = m.get("units") or []
        done = sum(1 for u in units if u.get("done"))
        modules.append(
            {
                "id": m.get("id"),
                "name": m.get("name"),
                "prereqs": list(m.get("prereqs") or []),
                "elective": bool(m.get("elective")),
                "units_done": done,
                "units_total": len(units),
                "units": units,
            }
        )
    summary["modules"] = modules
    summary["meta"] = item.get("meta") or {}
    summary["next_units"] = next_units(item.get("curriculum") or {}, n=3)
    return summary


def collect_next(
    key: str | None = None,
    *,
    n: int = 3,
    root: str | None = None,
    as_of: str | None = None,
) -> dict:
    day = _as_of(as_of)
    paths = load_paths(root)
    if key:
        paths = [p for p in paths if p.get("key") == key or (p.get("dir") or "").endswith(key)]
    else:
        paths = [
            p for p in paths
            if str((p.get("meta") or {}).get("status") or "active").lower() == "active"
        ]
    out: list[dict] = []
    for p in paths:
        units = next_units(p.get("curriculum") or {}, n=n)
        out.append(
            {
                "key": p.get("key"),
                "label": (p.get("meta") or {}).get("label") or p.get("key"),
                "units": units,
            }
        )
    return {"as_of": day, "paths": out}


def collect_check(key: str | None = None, *, root: str | None = None) -> dict:
    paths = load_paths(root)
    if key:
        paths = [p for p in paths if p.get("key") == key or (p.get("dir") or "").endswith(key)]
    static = _static_keys()
    results: list[dict] = []
    error_count = 0
    warning_count = 0
    for p in paths:
        cur = p.get("curriculum") or {}
        issues = validate_curriculum(cur, static_keys=static)
        parse_warnings = [
            {"level": "warning", "code": "parse_warning", "message": w.get("reason"), "line": w.get("line")}
            for w in (p.get("warnings") or [])
        ]
        all_issues = issues + parse_warnings
        errs = [i for i in all_issues if i.get("level") == "error"]
        warns = [i for i in all_issues if i.get("level") != "error"]
        error_count += len(errs)
        warning_count += len(warns)
        results.append(
            {
                "key": p.get("key"),
                "errors": errs,
                "warnings": warns,
                "ok": not errs,
            }
        )
    return {
        "results": results,
        "error_count": error_count,
        "warning_count": warning_count,
        "ok": error_count == 0,
    }


def _topic_keys_for_path(item: dict) -> list[str]:
    """路径 key + aliases（去重保序），供 learning_logs 汇总。"""
    meta = item.get("meta") or {}
    entry = catalog_entry(meta) or {
        "key": item.get("key"),
        "aliases": list(meta.get("aliases") or []),
    }
    keys: list[str] = []
    seen: set[str] = set()
    for raw in [entry.get("key"), item.get("key"), *(entry.get("aliases") or [])]:
        s = str(raw or "").strip()
        if not s:
            continue
        folded = s.casefold()
        if folded in seen:
            continue
        seen.add(folded)
        keys.append(s)
    return keys


def sum_learning_hours_for_keys(conn, topic_keys: list[str]) -> float:
    """SQL 汇总 ``learning_logs.minutes`` → 小时；无键返回 0.0。"""
    keys = [k for k in topic_keys if k]
    if not keys:
        return 0.0
    placeholders = ",".join("?" * len(keys))
    row = conn.execute(
        f"SELECT COALESCE(SUM(minutes), 0) FROM learning_logs "
        f"WHERE topic_key IN ({placeholders})",
        keys,
    ).fetchone()
    minutes = float(row[0] or 0) if row else 0.0
    return round(minutes / 60.0, 2)


def collect_stats(
    key: str,
    conn,
    *,
    root: str | None = None,
) -> dict | None:
    """已完成单元预计总时长 vs learning_logs 实际总时长 → 估算系数。"""
    item = load_path(key, root=root)
    if item is None:
        return None
    prog = item.get("progress") or {}
    planned = prog.get("hours_done")
    topic_keys = _topic_keys_for_path(item)
    actual = sum_learning_hours_for_keys(conn, topic_keys)
    coef = estimation_coefficient(planned, actual)
    meta = item.get("meta") or {}
    return {
        "key": item.get("key"),
        "label": meta.get("label") or item.get("key"),
        "topic_keys": topic_keys,
        "units_done": prog.get("units_done"),
        "units_total": prog.get("units_total"),
        **coef,
    }


def collect_docs(
    key: str,
    *,
    root: str | None = None,
    max_chars: int = 2400,
    weekly_sections: int = 3,
) -> dict | None:
    """只读路径文档摘要（知识地图 / 选材表 / 近期周检）。"""
    return load_path_docs(
        key,
        root=root,
        max_chars=max_chars,
        weekly_sections=weekly_sections,
    )


def render_list(data: dict) -> str:
    lines = [f"学习路径（as_of {data['as_of']}）· {data['count']} 条"]
    if not data["paths"]:
        lines.append("（无路径；可用 path new 创建骨架）")
        return "\n".join(lines)
    for p in data["paths"]:
        prog = p.get("progress") or {}
        pace_info = p.get("pace") or {}
        nxt = p.get("next")
        nxt_s = (
            f"{nxt.get('module_id')}-{nxt.get('id')} {nxt.get('name')}"
            if nxt else "—"
        )
        lines.append(
            f"- {p.get('label')} [{p.get('key')}] "
            f"{p.get('status')} · 进度 {prog.get('units_done')}/{prog.get('units_total')} "
            f"({prog.get('pct')}%, 主干 {prog.get('core_pct')}%) · "
            f"节奏 {pace_info.get('label')} · 下一课 {nxt_s}"
        )
    return "\n".join(lines)


def render_show(data: dict) -> str:
    prog = data.get("progress") or {}
    pace_info = data.get("pace") or {}
    lines = [
        f"{data.get('label')} [{data.get('key')}] · {data.get('status')}",
        f"进度 {prog.get('units_done')}/{prog.get('units_total')} "
        f"({prog.get('pct')}%, 主干 {prog.get('core_pct')}%) · "
        f"节奏 {pace_info.get('label')} "
        f"(expected {pace_info.get('expected_h')}h / actual {pace_info.get('actual_h')}h)",
        "模块：",
    ]
    for m in data.get("modules") or []:
        tag = "选修" if m.get("elective") else "主干"
        pr = ",".join(m.get("prereqs") or []) or "无"
        lines.append(
            f"  {m.get('id')} {m.get('name')} [{tag}] 先修:{pr} "
            f"{m.get('units_done')}/{m.get('units_total')}"
        )
        for u in m.get("units") or []:
            mark = "x" if u.get("done") else " "
            redo = " ⟲" if u.get("redo") else ""
            hrs = u.get("hours")
            hrs_s = f"{hrs}h" if hrs is not None else "?"
            lines.append(f"    - [{mark}] {u.get('id')} {u.get('name')} · {hrs_s}{redo}")
    nxt = data.get("next_units") or []
    if nxt:
        lines.append("下一课：")
        for u in nxt:
            redo = " ⟲" if u.get("redo") else ""
            lines.append(f"  - {u.get('module_id')}-{u.get('id')} {u.get('name')}{redo}")
    warns = data.get("warnings") or []
    if warns:
        lines.append("格式提示：")
        for w in warns:
            lines.append(f"  L{w.get('line')}: {w.get('reason')}")
    return "\n".join(lines)


def render_next(data: dict) -> str:
    lines = [f"下一课（as_of {data['as_of']}）"]
    if not data.get("paths"):
        lines.append("（无进行中路径）")
        return "\n".join(lines)
    for p in data["paths"]:
        lines.append(f"{p.get('label')} [{p.get('key')}]")
        units = p.get("units") or []
        if not units:
            lines.append("  （暂无未完成单元）")
            continue
        for u in units:
            redo = " ⟲" if u.get("redo") else ""
            lines.append(f"  - {u.get('module_id')}-{u.get('id')} {u.get('name')}{redo}")
    return "\n".join(lines)


def render_check(data: dict) -> str:
    lines = [
        f"path check · errors={data['error_count']} warnings={data['warning_count']}"
    ]
    for r in data.get("results") or []:
        flag = "OK" if r.get("ok") else "ERR"
        lines.append(f"[{flag}] {r.get('key')}")
        for i in (r.get("errors") or []) + (r.get("warnings") or []):
            lines.append(f"  - {i.get('level')}: {i.get('message')}")
    return "\n".join(lines)


def render_stats(data: dict) -> str:
    planned = data.get("planned_h")
    actual = data.get("actual_h")
    coef = data.get("coefficient")
    planned_s = f"{planned:g}h" if isinstance(planned, (int, float)) else "—"
    actual_s = f"{actual:g}h" if isinstance(actual, (int, float)) else "—"
    if coef is None:
        coef_s = "—（样本不足：需已完成单元有预计时长且有 learning_logs）"
    else:
        coef_s = f"{coef:g}×（实际 ÷ 预计；>1 表示偏慢于估算）"
    keys = ", ".join(data.get("topic_keys") or []) or "—"
    return "\n".join(
        [
            f"path stats · {data.get('label')} [{data.get('key')}]",
            f"已完成单元 {data.get('units_done')}/{data.get('units_total')} · "
            f"预计累计 {planned_s} · 实际累计 {actual_s}",
            f"估算系数 {coef_s}",
            f"匹配 topic_key: {keys}",
        ]
    )


def render_sync_weread(data: dict) -> str:
    lines = [
        f"path sync-weread [{data.get('key')}] · "
        f"{'apply' if data.get('apply') else 'dry-run'} · "
        f"新增 {data.get('new_total', 0)}"
    ]
    if data.get("soft_fail"):
        lines.append(f"soft-fail: {data.get('message') or ''}")
    elif data.get("message"):
        lines.append(str(data.get("message")))
    for b in data.get("books") or []:
        if b.get("skipped"):
            lines.append(
                f"- {b.get('title')} · 跳过（{b.get('skip_reason') or '—'}）"
            )
            continue
        flag = "已写入" if b.get("written") else ("将新增" if b.get("new") else "无新增")
        lines.append(
            f"- {b.get('title')} [{b.get('book_id')}] · {flag} {b.get('new', 0)}"
            f"（已有跳过 {b.get('skipped_existing', 0)}）"
        )
    return "\n".join(lines)


def _print_json(payload: Any) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def render_cards_sync(data: dict[str, Any]) -> str:
    if not data.get("ok") and data.get("error") == "not_found":
        return f"未找到路径: {data.get('path_key')}"
    if "results" in data:
        lines = [
            f"卡片同步 · {data.get('paths', 0)} 条路径 · "
            f"入库 {data.get('upserted', 0)} · 归档 {data.get('archived', 0)} · "
            f"活跃 {data.get('cards', 0)}"
        ]
        for r in data.get("results") or []:
            if not r.get("ok"):
                lines.append(f"  - {r.get('path_key')}: 失败 ({r.get('error')})")
                continue
            lines.append(
                f"  - {r.get('label') or r.get('path_key')}: "
                f"+{r.get('upserted', 0)} / 归档 {r.get('archived', 0)} / 活跃 {r.get('cards', 0)}"
            )
        return "\n".join(lines)
    return (
        f"卡片同步 · {data.get('label') or data.get('path_key')}: "
        f"入库 {data.get('upserted', 0)} · 归档 {data.get('archived', 0)} · "
        f"活跃 {data.get('cards', 0)}"
    )


def render_cards_due(data: dict[str, Any]) -> str:
    cards = data.get("cards") or []
    head = f"到期卡片 {data.get('count', len(cards))} 张"
    if data.get("path_key"):
        head += f" · {data['path_key']}"
    head += f"（as_of {data.get('as_of')}）"
    if not cards:
        return head + "\n（无）"
    lines = [head]
    for c in cards:
        lines.append(
            f"- [{c.get('stage')}] {c.get('due_date')} · {c.get('unit_id')} · "
            f"{c.get('question')}  [{c.get('card_key')}]"
        )
    return "\n".join(lines)


def collect_cards_due(
    conn,
    key: str | None = None,
    *,
    as_of: str | None = None,
    limit: int | None = None,
) -> dict[str, Any]:
    from ..storage import cards_repo

    day = _as_of(as_of)
    cards = cards_repo.list_due(
        conn, path_key=key, as_of=day, limit=limit
    )
    return {
        "as_of": day,
        "path_key": key,
        "count": len(cards),
        "cards": cards,
    }


def _cmd_cards_sync(args, root: str | None) -> int:
    from ..pipeline.cards_sync import sync_all_cards, sync_path_cards
    from ..storage.db import init_db

    conn = init_db()
    try:
        if args.key:
            data = sync_path_cards(
                conn, args.key, root=root, as_of=args.as_of
            )
        else:
            data = sync_all_cards(conn, root=root, as_of=args.as_of)
    finally:
        conn.close()
    if args.json:
        _print_json(data)
    else:
        print(render_cards_sync(data))
    if not data.get("ok") and data.get("error") == "not_found":
        return 1
    return 0


def _cmd_cards_due(args, root: str | None) -> int:
    from ..storage.db import init_db

    # root 仅占位：due 查库，不扫 md
    del root
    conn = init_db()
    try:
        data = collect_cards_due(conn, args.key, as_of=args.as_of)
    finally:
        conn.close()
    if args.json:
        _print_json(data)
    else:
        print(render_cards_due(data))
    return 0


def _cmd_cards_review(args, root: str | None) -> int:
    """交互翻卡：打印问句，读入 会/模糊/不会（或 1/2/3）。"""
    from ..core.cards import RATING_DONT, RATING_FUZZY, RATING_KNOW
    from ..storage import cards_repo
    from ..storage.db import init_db

    del root
    aliases = {
        "1": RATING_KNOW, "会": RATING_KNOW, "y": RATING_KNOW, "know": RATING_KNOW,
        "2": RATING_FUZZY, "模糊": RATING_FUZZY, "f": RATING_FUZZY, "fuzzy": RATING_FUZZY,
        "3": RATING_DONT, "不会": RATING_DONT, "n": RATING_DONT, "dont": RATING_DONT,
        "q": None, "quit": None, "exit": None, "": None,
    }
    conn = init_db()
    reviewed: list[dict[str, Any]] = []
    try:
        due = cards_repo.list_due(
            conn, path_key=args.key, as_of=args.as_of, limit=args.limit
        )
        if args.json and not sys.stdin.isatty():
            # 非交互 + json：只列出到期卡，不评分
            _print_json({
                "as_of": _as_of(args.as_of),
                "path_key": args.key,
                "limit": args.limit,
                "due": due,
                "reviewed": [],
                "note": "非交互模式未评分；请在 TTY 下运行或先 sync",
            })
            return 0
        if not due:
            msg = {"ok": True, "reviewed": [], "message": "无到期卡片"}
            if args.json:
                _print_json(msg)
            else:
                print("无到期卡片")
            return 0
        for i, card in enumerate(due, 1):
            print(
                f"\n[{i}/{len(due)}] {card.get('unit_id')} · stage {card.get('stage')}\n"
                f"问：{card.get('question')}\n"
                f"（回车显示答案）",
                flush=True,
            )
            try:
                input()
            except EOFError:
                break
            print(f"答：{card.get('answer')}\n评分：1=会 / 2=模糊 / 3=不会（q 退出）", flush=True)
            try:
                raw = input("> ").strip().lower()
            except EOFError:
                break
            rating = aliases.get(raw, raw)
            if rating is None:
                break
            if rating not in {RATING_KNOW, RATING_FUZZY, RATING_DONT}:
                print(f"跳过（无法识别: {raw}）")
                continue
            try:
                out = cards_repo.review_card(
                    conn, card["card_key"], rating, reviewed_on=_as_of(args.as_of)
                )
                conn.commit()
            except ValueError as e:
                print(f"失败: {e}")
                continue
            reviewed.append(out)
            print(
                f"→ {out['rating']} · stage {out['prev_stage']}→{out['next_stage']} · "
                f"下次 {out['card'].get('due_date')}"
            )
    finally:
        conn.close()
    payload = {
        "ok": True,
        "reviewed_count": len(reviewed),
        "reviewed": [
            {
                "card_key": r["card"]["card_key"],
                "rating": r["rating"],
                "prev_stage": r["prev_stage"],
                "next_stage": r["next_stage"],
                "due_date": r["card"].get("due_date"),
            }
            for r in reviewed
        ],
    }
    if args.json:
        _print_json(payload)
    else:
        print(f"\n本轮复习 {len(reviewed)} 张")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="path", description="学习路径助手")
    parser.add_argument("--root", default=None, help="学习路径根目录（默认 config）")
    parser.add_argument("--as-of", default=None, help="节奏锚点日 YYYY-MM-DD")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_list = sub.add_parser("list", help="列出路径")
    p_list.add_argument("--json", action="store_true")

    p_show = sub.add_parser("show", help="路径详情")
    p_show.add_argument("key")
    p_show.add_argument("--json", action="store_true")

    p_next = sub.add_parser("next", help="下一课")
    p_next.add_argument("key", nargs="?")
    p_next.add_argument("--n", type=int, default=3)
    p_next.add_argument("--json", action="store_true")

    p_check = sub.add_parser("check", help="校验")
    p_check.add_argument("key", nargs="?")
    p_check.add_argument("--json", action="store_true")

    p_new = sub.add_parser("new", help="创建骨架")
    p_new.add_argument("label")
    p_new.add_argument("--key", required=True)
    p_new.add_argument("--json", action="store_true")

    p_sync = sub.add_parser("sync-weread", help="微信读书划线归档到路径笔记")
    p_sync.add_argument("key")
    p_sync.add_argument("--apply", action="store_true", help="实际写入（默认 dry-run）")
    p_sync.add_argument("--json", action="store_true")

    p_quiz = sub.add_parser("quiz", help="AI 辅助月考出题草稿（LP-N4）")
    p_quiz.add_argument("key")
    p_quiz.add_argument("--month", required=True, help="YYYY-MM")
    p_quiz.add_argument(
        "--preview", action="store_true", help="零写盘，打印脱敏 payload / 草稿预览"
    )
    p_quiz.add_argument(
        "--apply", action="store_true", help="写入检验/YYYY-MM-月考.md（已存在不覆盖）"
    )
    p_quiz.add_argument(
        "--yes-send",
        action="store_true",
        help="deepseek 外发确认（须先 --preview 审看；无此旗标则拒绝发送）",
    )
    p_quiz.add_argument(
        "--provider",
        default=None,
        help="workbuddy|deepseek（默认跟 DAILYLUMEN_LLM_MODE）",
    )
    p_quiz.add_argument("--json", action="store_true")

    p_rev = sub.add_parser("review-draft", help="AI 辅助周检草稿（LP-N4）")
    p_rev.add_argument("key")
    p_rev.add_argument("--preview", action="store_true", help="零写盘预览")
    p_rev.add_argument("--apply", action="store_true", help="追加写入周检.md")
    p_rev.add_argument(
        "--yes-send",
        action="store_true",
        help="deepseek 外发确认（须先 --preview；无此旗标则拒绝发送）",
    )
    p_rev.add_argument(
        "--provider",
        default=None,
        help="workbuddy|deepseek（默认跟 DAILYLUMEN_LLM_MODE）",
    )
    p_rev.add_argument("--json", action="store_true")

    p_stats = sub.add_parser("stats", help="投入校准：预计 vs 实际时长（LP-N5）")
    p_stats.add_argument("key")
    p_stats.add_argument("--json", action="store_true")

    p_cards = sub.add_parser("cards", help="卡片间隔重复（LP-N2）")
    cards_sub = p_cards.add_subparsers(dest="cards_cmd", required=True)
    p_cs = cards_sub.add_parser("sync", help="扫描笔记/*.md 同步入库")
    p_cs.add_argument("key", nargs="?")
    p_cs.add_argument("--json", action="store_true")
    p_cd = cards_sub.add_parser("due", help="列出到期卡片")
    p_cd.add_argument("key", nargs="?")
    p_cd.add_argument("--json", action="store_true")
    p_cr = cards_sub.add_parser("review", help="交互翻卡评分")
    p_cr.add_argument("key", nargs="?")
    p_cr.add_argument("--limit", type=int, default=5)
    p_cr.add_argument("--json", action="store_true")

    args = parser.parse_args(argv)
    root = args.root

    if args.cmd == "list":
        listed = collect_list(root=root, as_of=args.as_of)
        if args.json:
            _print_json(listed)
        else:
            print(render_list(listed))
        return 0

    if args.cmd == "show":
        shown = collect_show(args.key, root=root, as_of=args.as_of)
        if shown is None:
            print(f"未找到路径: {args.key}", file=sys.stderr)
            return 1
        if args.json:
            _print_json(shown)
        else:
            print(render_show(shown))
        return 0

    if args.cmd == "next":
        nxt = collect_next(args.key, n=args.n, root=root, as_of=args.as_of)
        if args.json:
            _print_json(nxt)
        else:
            print(render_next(nxt))
        return 0

    if args.cmd == "check":
        data = collect_check(args.key, root=root)
        if args.json:
            _print_json(data)
        else:
            print(render_check(data))
        return 0 if data.get("ok") else 1

    if args.cmd == "new":
        try:
            dest = scaffold_path(args.label, args.key, root=root)
        except FileExistsError as e:
            payload = {"ok": False, "error": "exists", "path": str(e)}
            if args.json:
                _print_json(payload)
            else:
                print(f"已存在，拒绝覆盖: {e}", file=sys.stderr)
            return 1
        except (ValueError, FileNotFoundError) as e:
            if args.json:
                _print_json({"ok": False, "error": str(e)})
            else:
                print(str(e), file=sys.stderr)
            return 2
        payload = {"ok": True, "path": dest, "key": args.key, "label": args.label}
        if args.json:
            _print_json(payload)
        else:
            print(f"已创建: {dest}")
        return 0

    if args.cmd == "sync-weread":
        from ..pipeline.weread_archive import sync_path_weread

        data = sync_path_weread(args.key, apply=bool(args.apply), root=root)
        if args.json:
            _print_json(data)
        else:
            print(render_sync_weread(data))
        # soft-fail / dry-run / apply success → 0；仅路径/选材表缺失等硬错误非 0
        if data.get("soft_fail"):
            return 0
        if not data.get("ok"):
            return 1
        return 0

    if args.cmd == "quiz":
        from .path_ai import render_quiz_result, run_quiz

        apply = bool(args.apply)
        preview = bool(args.preview) or not apply
        if apply and args.preview:
            print("请只选 --preview 或 --apply 之一（同时给出时以 --apply 为准）", file=sys.stderr)
        data = run_quiz(
            args.key,
            month=args.month,
            preview=preview and not apply,
            apply=apply,
            yes_send=bool(args.yes_send),
            mode=args.provider,
            root=root,
        )
        if args.json:
            # 完整 draft/pack 可能很大；json 仍给，但 redacted 保留
            _print_json(data)
        else:
            print(render_quiz_result(data))
        return 0 if data.get("ok") else 1

    if args.cmd == "review-draft":
        from .path_ai import render_review_result, run_review_draft

        apply = bool(args.apply)
        preview = bool(args.preview) or not apply
        if apply and args.preview:
            print("请只选 --preview 或 --apply 之一（同时给出时以 --apply 为准）", file=sys.stderr)
        data = run_review_draft(
            args.key,
            preview=preview and not apply,
            apply=apply,
            yes_send=bool(args.yes_send),
            mode=args.provider,
            root=root,
            as_of=args.as_of,
        )
        if args.json:
            _print_json(data)
        else:
            print(render_review_result(data))
        return 0 if data.get("ok") else 1

    if args.cmd == "cards":
        if args.cards_cmd == "sync":
            return _cmd_cards_sync(args, root)
        if args.cards_cmd == "due":
            return _cmd_cards_due(args, root)
        if args.cards_cmd == "review":
            return _cmd_cards_review(args, root)
        print(f"未知 cards 子命令: {args.cards_cmd}", file=sys.stderr)
        return 2

    if args.cmd == "stats":
        from ..storage.db import init_db

        conn = init_db()
        try:
            data = collect_stats(args.key, conn, root=root)
        finally:
            conn.close()
        if data is None:
            print(f"未找到路径: {args.key}", file=sys.stderr)
            return 1
        if args.json:
            _print_json(data)
        else:
            print(render_stats(data))
        return 0

    return 2


if __name__ == "__main__":
    raise SystemExit(main())

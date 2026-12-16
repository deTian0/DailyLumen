"""B3: doctor 数据一致性检查（孤儿记录、日期断档、评分漂移、重复键）与安全自动修复。"""
from __future__ import annotations

from typing import Any

from ..storage.db import snapshot_database

_DATE_CHILD_TABLES: tuple[str, ...] = (
    "personal_tracks",
    "promises",
    "nutrition_items",
    "learning_logs",
    "training_sessions",
)


def _existing_tables(conn) -> set[str]:
    return {
        r[0]
        for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }


def find_orphan_records(conn) -> list[dict[str, Any]]:
    """检测子表中找不到对应 daily_reviews.date（或 training_sessions.id）的孤儿记录。"""
    tables = _existing_tables(conn)
    if "daily_reviews" not in tables:
        return []
    orphans: list[dict[str, Any]] = []
    for tbl in _DATE_CHILD_TABLES:
        if tbl not in tables:
            continue
        rows = conn.execute(
            f"SELECT date, COUNT(*) FROM {tbl} "
            "WHERE date NOT IN (SELECT date FROM daily_reviews) "
            "GROUP BY date ORDER BY date"
        ).fetchall()
        for d, cnt in rows:
            orphans.append({"table": tbl, "date": str(d), "count": int(cnt)})
    if "training_items" in tables and "training_sessions" in tables:
        cnt = conn.execute(
            "SELECT COUNT(*) FROM training_items ti "
            "WHERE NOT EXISTS ("
            "  SELECT 1 FROM training_sessions ts "
            "  WHERE ts.date = ti.date AND ts.session_key = ti.session_key"
            ")"
        ).fetchone()[0]
        if cnt:
            orphans.append({"table": "training_items", "date": None, "count": int(cnt)})
    return orphans


def find_duplicate_keys(conn) -> list[dict[str, Any]]:
    """检测语义重复键：同日同一 item_key 同时存在裸键与带时段键，或同日重复承诺文本。"""
    tables = _existing_tables(conn)
    dups: list[dict[str, Any]] = []
    if "personal_tracks" in tables:
        rows = conn.execute(
            "SELECT date, item_key, COUNT(*) FROM personal_tracks "
            "GROUP BY date, item_key "
            "HAVING SUM(CASE WHEN track_key = item_key THEN 1 ELSE 0 END) > 0 "
            "   AND SUM(CASE WHEN track_key LIKE item_key || '@%' THEN 1 ELSE 0 END) > 0 "
            "ORDER BY date, item_key"
        ).fetchall()
        for d, key, cnt in rows:
            dups.append({"table": "personal_tracks", "date": str(d), "key": str(key), "count": int(cnt)})
    if "promises" in tables:
        rows = conn.execute(
            "SELECT date, kind, text, COUNT(*) FROM promises "
            "GROUP BY date, kind, text HAVING COUNT(*) > 1 ORDER BY date"
        ).fetchall()
        for d, kind, text, cnt in rows:
            dups.append({"table": "promises", "date": str(d), "key": f"{kind}:{text[:24]}", "count": int(cnt)})
    return dups


def find_field_range_issues(conn) -> list[dict[str, Any]]:
    """R1.4：睡眠效率 / 入睡偏差范围检查（老库 ALTER 无 CHECK，靠 doctor 兜底）。"""
    tables = _existing_tables(conn)
    if "daily_reviews" not in tables:
        return []
    cols = {r[1] for r in conn.execute("PRAGMA table_info(daily_reviews)")}
    issues: list[dict[str, Any]] = []
    if "sleep_efficiency_pct" in cols:
        rows = conn.execute(
            "SELECT date, sleep_efficiency_pct FROM daily_reviews "
            "WHERE sleep_efficiency_pct IS NOT NULL "
            "AND (sleep_efficiency_pct < 0 OR sleep_efficiency_pct > 100) "
            "ORDER BY date"
        ).fetchall()
        for d, v in rows:
            issues.append({
                "date": str(d),
                "field": "sleep_efficiency_pct",
                "value": int(v),
                "expected": "0–100",
            })
    if "bedtime_dev_min" in cols:
        # 软范围 ±180；超出标 warn（与 vision suspicious 对齐）
        rows = conn.execute(
            "SELECT date, bedtime_dev_min FROM daily_reviews "
            "WHERE bedtime_dev_min IS NOT NULL "
            "AND (bedtime_dev_min < -180 OR bedtime_dev_min > 180) "
            "ORDER BY date"
        ).fetchall()
        for d, v in rows:
            issues.append({
                "date": str(d),
                "field": "bedtime_dev_min",
                "value": int(v),
                "expected": "-180–180",
            })
    return issues


def check_consistency(
    conn,
    *,
    history_gaps: list[tuple[str, str, int]] | None = None,
    score_drift_items: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """执行一致性检查，返回带严重级别与可复制修复命令的清单。"""
    findings: list[dict[str, Any]] = []

    orphans = find_orphan_records(conn)
    if orphans:
        total = sum(o["count"] for o in orphans)
        findings.append({
            "code": "orphan_records",
            "severity": "error",
            "title": "孤儿记录",
            "count": total,
            "details": orphans,
            "fix_cmd": "python -m review_tool doctor --fix",
            "auto_fixable": True,
        })

    dups = find_duplicate_keys(conn)
    if dups:
        findings.append({
            "code": "duplicate_keys",
            "severity": "error",
            "title": "重复键",
            "count": len(dups),
            "details": dups,
            "fix_cmd": "python -m review_tool ingest --prune-tracks",
            "auto_fixable": False,
        })

    gaps = list(history_gaps or [])
    if gaps:
        norm_gaps = [
            g if isinstance(g, dict) else {"start": g[0], "end": g[1], "days": int(g[2])}
            for g in gaps
        ]
        findings.append({
            "code": "date_gaps",
            "severity": "warn",
            "title": "日期断档",
            "count": sum(int(g.get("days", 0)) for g in norm_gaps),
            "details": norm_gaps,
            "fix_cmd": "python -m review_tool ingest",
            "auto_fixable": False,
        })

    drifts = list(score_drift_items or [])
    if drifts:
        findings.append({
            "code": "score_drift",
            "severity": "warn",
            "title": "评分与原文字段不一致",
            "count": len(drifts),
            "details": drifts[:20],
            "fix_cmd": "python -m review_tool recompute-scores --apply",
            "auto_fixable": False,
        })

    range_issues = find_field_range_issues(conn)
    if range_issues:
        findings.append({
            "code": "field_range",
            "severity": "warn",
            "title": "字段数值超出范围",
            "count": len(range_issues),
            "details": range_issues[:20],
            "fix_cmd": "检查 sleep_efficiency_pct(0–100) / bedtime_dev_min(±180)",
            "auto_fixable": False,
        })

    return findings


def apply_safe_fixes(
    conn,
    *,
    db_path: str | None = None,
    backup_dir: str | None = None,
) -> dict[str, Any]:
    """仅安全自动修复孤儿记录（修改前先走 B1 快照备份）；其余项只提示不自动改。"""
    orphans = find_orphan_records(conn)
    if not orphans:
        return {"backup_path": None, "fixed": [], "total_deleted": 0}

    backup_path = (
        snapshot_database(db_path, source="doctor-fix", backup_dir=backup_dir)
        if db_path
        else None
    )
    tables = _existing_tables(conn)
    fixed: list[dict[str, Any]] = []
    total_deleted = 0
    for tbl in _DATE_CHILD_TABLES:
        if tbl not in tables:
            continue
        cur = conn.execute(
            f"DELETE FROM {tbl} WHERE date NOT IN (SELECT date FROM daily_reviews)"
        )
        if cur.rowcount and cur.rowcount > 0:
            fixed.append({"table": tbl, "deleted": int(cur.rowcount)})
            total_deleted += int(cur.rowcount)
    if "training_items" in tables and "training_sessions" in tables:
        cur = conn.execute(
            "DELETE FROM training_items "
            "WHERE NOT EXISTS ("
            "  SELECT 1 FROM training_sessions ts "
            "  WHERE ts.date = training_items.date AND ts.session_key = training_items.session_key"
            ")"
        )
        if cur.rowcount and cur.rowcount > 0:
            fixed.append({"table": "training_items", "deleted": int(cur.rowcount)})
            total_deleted += int(cur.rowcount)
    conn.commit()
    return {
        "backup_path": backup_path,
        "fixed": fixed,
        "total_deleted": total_deleted,
    }

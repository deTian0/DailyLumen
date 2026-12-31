"""有序 Schema 迁移注册表与规范化执行器（B2）。

所有迁移步骤通过 ``schema_version`` 表审计记录；每次迁移执行前自动调用 B1
``snapshot_database`` 备份，迁移后强制执行 ``PRAGMA integrity_check`` 与
``PRAGMA foreign_key_check``。
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from ..db import (
    SCHEMA_VERSION,
    migrate,
    open_db,
    open_readonly_db,
    snapshot_database,
)

SCHEMA_VERSION_DDL = """
CREATE TABLE IF NOT EXISTS schema_version (
    version    INTEGER PRIMARY KEY,
    name       TEXT NOT NULL,
    applied_at TEXT NOT NULL
);
"""


@dataclass(frozen=True)
class MigrationSpec:
    version: int
    name: str
    description: str


MIGRATIONS: tuple[MigrationSpec, ...] = (
    MigrationSpec(1, "001_initial_daily_reviews", "初始化 daily_reviews 核心表"),
    MigrationSpec(2, "002_exercise_src_and_scores", "补充 exercise_src 与四维评分列"),
    MigrationSpec(3, "003_personal_tracks_norm", "personal_tracks 归一化与 track_key"),
    MigrationSpec(4, "004_exercise_src_zero", "daily_reviews 重建以放行 exercise_src='zero'"),
    MigrationSpec(5, "005_body_metrics", "新增 body_metrics 体征表"),
    MigrationSpec(6, "006_training_tables", "新增 training_sessions / training_items 训练表"),
    MigrationSpec(7, "007_habit_logs", "新增 habit_logs 行为习惯表"),
    MigrationSpec(8, "008_learning_tables", "新增 learning_logs / review_queue 学习表"),
    MigrationSpec(9, "009_nutrition_items", "新增 nutrition_items 食物明细表"),
    MigrationSpec(10, "010_promises", "新增 promises 承诺对账表"),
    MigrationSpec(11, "011_clickup_done", "新增 clickup_done 完成任务快照表"),
    MigrationSpec(12, "012_sleep_structure_cols", "daily_reviews 新增睡眠结构三列（nap_min/deep_sleep_pct/awake_count）"),
    MigrationSpec(13, "013_data_sources", "新增 data_sources 客观字段来源标记表"),
    MigrationSpec(14, "014_import_log", "新增 import_log 导入文件去重日志"),
    MigrationSpec(15, "015_app_usage", "新增 app_usage 按应用屏幕使用明细表"),
    MigrationSpec(16, "016_steps", "daily_reviews 新增 steps 步数列"),
    MigrationSpec(17, "017_experiments", "新增 experiments 行为实验表"),
    MigrationSpec(18, "018_sleep_efficiency_regularity", "daily_reviews 新增 sleep_efficiency_pct / bedtime_dev_min"),
    MigrationSpec(19, "019_learning_cards", "新增 learning_cards / card_reviews 卡片间隔重复表"),
    MigrationSpec(20, "020_finance_tables", "新增 fin_transactions / fin_balance_snapshots / fin_budgets / fin_txn_overrides 财务表"),
    MigrationSpec(21, "021_media_assets_and_details", "扩展睡眠分期/体征/活力与食物份量列，新增 screen_hourly / cardio_rides / inbody_reports / media_assets 表"),
)


def ensure_schema_version_table(conn) -> None:
    """幂等创建 ``schema_version`` 审计表。"""
    conn.execute(SCHEMA_VERSION_DDL)


def applied_versions(conn) -> list[dict[str, Any]]:
    """读取 ``schema_version`` 中已记录的版本列表；表不存在时返回空列表。"""
    exists = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_version'"
    ).fetchone()
    if not exists:
        return []
    rows = conn.execute(
        "SELECT version, name, applied_at FROM schema_version ORDER BY version ASC"
    ).fetchall()
    return [{"version": int(r[0]), "name": str(r[1]), "applied_at": str(r[2])} for r in rows]


def pending_migrations(current_version: int) -> list[MigrationSpec]:
    """返回所有 ``version > current_version`` 的有序待执行迁移。"""
    return [m for m in MIGRATIONS if m.version > current_version]


def _post_checks(conn) -> tuple[bool, str, list[dict[str, Any]]]:
    ic_rows = conn.execute("PRAGMA integrity_check").fetchall()
    ic_msgs = [str(r[0]) for r in ic_rows]
    ic_ok = len(ic_msgs) == 1 and ic_msgs[0].lower() == "ok"
    fk_rows = conn.execute("PRAGMA foreign_key_check").fetchall()
    fk_issues = [
        {"table": r[0], "rowid": r[1], "parent": r[2], "fkid": r[3]}
        for r in fk_rows
    ]
    return ic_ok, "; ".join(ic_msgs), fk_issues


def run_migrations(
    db_path: str | None = None,
    *,
    dry_run: bool = False,
    backup_dir: str | None = None,
    verbose: bool = False,
) -> dict[str, Any]:
    """规范化执行数据库迁移：升级前备份 → 事务迁移 → 记录 schema_version → 完整性与外键校验。"""
    import os

    from ...config import DB_PATH

    target = db_path or DB_PATH
    is_memory = target == ":memory:"
    exists = (not is_memory) and os.path.isfile(target) and os.path.getsize(target) > 0

    if dry_run:
        if not exists:
            cur_v = 0
            recorded: list[dict[str, Any]] = []
        else:
            with open_readonly_db(target) as rconn:
                cur_v = int(rconn.execute("PRAGMA user_version").fetchone()[0])
                recorded = applied_versions(rconn)
        pend = pending_migrations(cur_v)
        return {
            "dry_run": True,
            "db_path": target,
            "current_version": cur_v,
            "target_version": SCHEMA_VERSION,
            "pending": [{"version": m.version, "name": m.name, "description": m.description} for m in pend],
            "recorded_versions": recorded,
            "would_backup": exists and bool(pend),
        }

    # 1. 升级前备份（复用 B1）
    cur_v = 0
    if exists:
        with open_readonly_db(target) as rconn:
            cur_v = int(rconn.execute("PRAGMA user_version").fetchone()[0])
    pend = pending_migrations(cur_v)
    backup_path: str | None = None
    if exists and pend:
        backup_path = snapshot_database(
            target,
            source=f"migrate-v{cur_v}-to-v{SCHEMA_VERSION}",
            backup_dir=backup_dir,
        )

    # 2. 事务执行迁移 + 写入 schema_version
    with open_db(target, init=False) as conn:
        info = migrate(conn, verbose=verbose)
        ensure_schema_version_table(conn)
        now_s = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        for m in MIGRATIONS:
            if m.version <= SCHEMA_VERSION:
                conn.execute(
                    "INSERT OR IGNORE INTO schema_version(version, name, applied_at) VALUES (?, ?, ?)",
                    (m.version, m.name, now_s),
                )
        conn.commit()

        # 3. 升级后校验：integrity_check + foreign_key_check
        ic_ok, ic_detail, fk_issues = _post_checks(conn)
        if not ic_ok:
            raise RuntimeError(f"迁移后 integrity_check 失败: {ic_detail}")
        if fk_issues:
            raise RuntimeError(f"迁移后 foreign_key_check 发现 {len(fk_issues)} 处外键异常")
        recorded = applied_versions(conn)

    return {
        "dry_run": False,
        "db_path": target,
        "backup_path": backup_path,
        "version_before": info["version_before"],
        "version_after": info["version_after"],
        "applied": [{"version": m.version, "name": m.name} for m in pend],
        "recorded_count": len(recorded),
        "integrity_check": ic_detail,
        "foreign_key_issues": fk_issues,
    }

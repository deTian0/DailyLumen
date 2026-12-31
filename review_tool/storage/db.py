"""SQLite 数据层：初始化、增量迁移、写入、查询。

所有公开函数都接收/返回 ``sqlite3.Connection``，便于测试时注入临时数据库。

两个安全设计：
- **迁移有版本**：``PRAGMA user_version`` 记录 schema 版本，``_MIGRATIONS`` 逐级升级，
  每次升级前检查目标列/表是否已就位，幂等且可重复执行。
- **upsert 默认不擦数据**：新值为 None 时保留库中旧值（COALESCE 语义），
  避免「重跑一次 ingest 把已有字段刷成空」；确需清空时显式传 ``overwrite=True``。
"""
from __future__ import annotations

import contextlib
import os
import re
import sqlite3
from collections.abc import Iterator
from datetime import datetime
from typing import Any

from ..config import BACKUP_DIR, BACKUP_KEEP_RECENT, BACKUP_KEEP_WEEKLY, DB_PATH, SCHEMA_PATH, SEARCH_DB_PATH
from ..core.tracks import normalize_legacy_item
from .schema_defs import (
    _ADD_COLUMNS,
    _ADD_NUTRITION_COLUMNS,
    _ALWAYS_OVERWRITE,
    _APP_USAGE_DDL,
    _BODY_ALWAYS_OVERWRITE,
    _BODY_METRICS_DDL,
    _CARD_REVIEWS_DDL,
    _CARDIO_RIDES_DDL,
    _CLICKUP_DONE_DDL,
    _DATA_SOURCES_DDL,
    _EXPERIMENTS_DDL,
    _FIN_BALANCE_SNAPSHOTS_DDL,
    _FIN_BUDGETS_DDL,
    _FIN_TRANSACTIONS_DDL,
    _FIN_TXN_OVERRIDES_DDL,
    _HABIT_LOGS_DDL,
    _IMPORT_LOG_DDL,
    _INBODY_REPORTS_DDL,
    _INDEXES,
    _LEARNING_CARDS_DDL,
    _LEARNING_LOGS_DDL,
    _MEDIA_ASSETS_DDL,
    _NUTRITION_ITEMS_DDL,
    _PROMISES_DDL,
    _REVIEW_QUEUE_DDL,
    _SCREEN_HOURLY_DDL,
    _TRACKS_DDL,
    _TRAINING_ITEMS_DDL,
    _TRAINING_SESSIONS_DDL,
    BODY_COLUMNS,
    COLUMNS,
    ITEM_COLUMNS,
    SCHEMA_VERSION,
    SESSION_COLUMNS,
    _table_columns,
    _table_names,
)
from .schema_defs import (  # 公开列常量保持原导入路径兼容
    CLICKUP_DONE_COLUMNS as CLICKUP_DONE_COLUMNS,
)
from .schema_defs import (
    HABIT_COLUMNS as HABIT_COLUMNS,
)
from .schema_defs import (
    LEARNING_COLUMNS as LEARNING_COLUMNS,
)
from .schema_defs import (
    NUTRITION_COLUMNS as NUTRITION_COLUMNS,
)
from .schema_defs import (
    PROMISES_COLUMNS as PROMISES_COLUMNS,
)
from .schema_defs import (
    QUEUE_COLUMNS as QUEUE_COLUMNS,
)


def _create_indexes(conn: sqlite3.Connection) -> None:
    """建索引（幂等）。必须在结构与列齐备之后调用。"""
    for ddl in _INDEXES:
        try:
            conn.execute(ddl)
        except sqlite3.OperationalError:
            # 极老的表可能缺少被索引的列，跳过即可（不影响功能）
            pass


def _migrate_daily_reviews(conn: sqlite3.Connection) -> None:
    """补齐 daily_reviews 缺失的列（幂等：表或列已存在则跳过）。

    新增 ``exercise_src`` 后，把**已有数值**的行标记为 ``'record'`` —— 因为
    在折算功能出现之前写进库的运动时长只可能来自字段填报。空值行保持 NULL。
    """
    if "daily_reviews" not in _table_names(conn):
        return
    cols = _table_columns(conn, "daily_reviews")
    for name, ddl in _ADD_COLUMNS:
        if name not in cols:
            conn.execute(ddl)

    # 回填前重新取列：极老的表可能连 exercise_min 都没有（本函数只补 _ADD_COLUMNS
    # 里列出的列），此时跳过回填，避免「引用不存在的列」而中断整个迁移。
    cols = _table_columns(conn, "daily_reviews")
    if {"exercise_min", "exercise_src"} <= cols:
        conn.execute(
            "UPDATE daily_reviews SET exercise_src='record' "
            "WHERE exercise_min IS NOT NULL AND exercise_src IS NULL"
        )


def _exec_schema(conn: sqlite3.Connection) -> None:
    """逐条执行 schema.sql 里的建表语句（不用 executescript）。

    executescript 会先 COMMIT，破坏重建的事务原子性；逐条 execute 则可以
    包在同一个事务里，中途失败整体回滚。
    """
    with open(SCHEMA_PATH, encoding="utf-8") as f:
        sql = f.read()
    sql = re.sub(r"--[^\n]*", "", sql)  # 去注释，避免分号切分踩到注释里的分号
    for stmt in (s.strip() for s in sql.split(";")):
        if stmt:
            conn.execute(stmt)


def _migrate_exercise_src_check(conn: sqlite3.Connection) -> list[str]:
    """v3 -> v4：exercise_src 的 CHECK 放行 'zero'（训练日未记录按 0 计）。

    SQLite 不能修改 CHECK 约束，只能重建表。要点：

    - **原子**：rename -> 重建 -> 搬运 -> 删旧表 -> 还原索引包在显式事务里，
      中途失败整体回滚（SQLite DDL 支持事务回滚）。
    - **断点续迁**：更早版本若中断会留下 daily_reviews_v3_old（数据在旧表），
      这里先把它恢复原名再正常重建。
    - **列交集搬运**：老库里可能存在 schema 之外的遗留列（如 supps_done），
      只拷贝两表共有的列，遗留列随备份留存、不阻塞迁移。

    返回被丢弃的遗留列名列表（无则空表）。
    """
    # 断点续迁：中断现场 = 新表(可能空) + daily_reviews_v3_old(有数据)
    if "daily_reviews_v3_old" in _table_names(conn):
        conn.execute("DROP TABLE IF EXISTS daily_reviews")
        conn.execute("ALTER TABLE daily_reviews_v3_old RENAME TO daily_reviews")

    if "daily_reviews" not in _table_names(conn):
        return []
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='daily_reviews'"
    ).fetchone()
    ddl = row[0] if row else ""
    # 极老表连 exercise_src 列都没有：交给 _migrate_daily_reviews 补列（无 CHECK，可写入）
    if not ddl or "exercise_src" not in ddl or "'zero'" in ddl:
        return []

    old_cols = _table_columns(conn, "daily_reviews")
    old_indexes = [
        r[0] for r in conn.execute(
            "SELECT sql FROM sqlite_master "
            "WHERE type='index' AND tbl_name='daily_reviews' AND sql IS NOT NULL"
        )
    ]

    conn.commit()  # 结束前置步骤可能开启的隐式事务
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute("ALTER TABLE daily_reviews RENAME TO daily_reviews_v3_old")
        _exec_schema(conn)
        new_cols = set(_table_columns(conn, "daily_reviews"))
        common = ", ".join(f'"{c}"' for c in old_cols if c in new_cols)
        dropped = [c for c in old_cols if c not in new_cols]
        conn.execute(
            f"INSERT INTO daily_reviews ({common}) "
            f"SELECT {common} FROM daily_reviews_v3_old"
        )
        conn.execute("DROP TABLE daily_reviews_v3_old")  # 旧索引随之消失
        for idx_ddl in old_indexes:
            conn.execute(idx_ddl)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return dropped



def _migrate_personal_tracks(conn: sqlite3.Connection) -> int:
    """把 personal_tracks 从「自由文本主键」升级为「规范 track_key 主键」。

    旧主键 ``(date, category, item)`` 让同一个规范项裂成多种形态，依从率无法聚合；
    此处按 ``tracks.normalize_legacy_item`` 重新归一化，**一条旧记录可能裂成多条**
    （例如「晨间-CoQ10 ×1 ＋ Exia 早3」→ coq10@morning + exia_am@morning）。

    返回迁移后的行数；无需迁移时返回 0。
    """
    if "personal_tracks" not in _table_names(conn):
        return 0
    if "track_key" in _table_columns(conn, "personal_tracks"):
        return 0

    old_rows = conn.execute(
        "SELECT date, category, item, done, note FROM personal_tracks"
    ).fetchall()

    merged: dict[tuple[str, str], dict] = {}
    for date, category, item, done, note in old_rows:
        for cat, track_key, item_key, item_label in normalize_legacy_item(item, category):
            key = (date, track_key)
            slot = merged.get(key)
            if slot is None:
                merged[key] = {
                    "category": cat, "item_key": item_key, "item": item_label,
                    "done": done, "note": note,
                }
            else:
                # 同一天同一项出现多条旧记录：任一条勾选即视为完成
                if done == 1:
                    slot["done"] = 1
                if slot["note"] is None and note is not None:
                    slot["note"] = note

    conn.execute("DROP TABLE personal_tracks")
    conn.execute(_TRACKS_DDL)
    conn.executemany(
        "INSERT INTO personal_tracks (date, track_key, category, item_key, item, done, note) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        [
            (date, track_key, v["category"], v["item_key"], v["item"], v["done"], v["note"])
            for (date, track_key), v in sorted(merged.items())
        ],
    )
    return len(merged)


def _migrate_body_metrics(conn: sqlite3.Connection) -> bool:
    """v4 → v5：建 ``body_metrics``（幂等）。返回是否新创建了表。"""
    if "body_metrics" in _table_names(conn):
        return False
    conn.execute(_BODY_METRICS_DDL)
    return True


def _migrate_training(conn: sqlite3.Connection) -> bool:
    """v5 → v6：建 ``training_sessions`` / ``training_items``（幂等）。

    返回是否本次新创建了任一表。
    """
    names = _table_names(conn)
    created = False
    if "training_sessions" not in names:
        conn.execute(_TRAINING_SESSIONS_DDL)
        created = True
    if "training_items" not in names:
        conn.execute(_TRAINING_ITEMS_DDL)
        created = True
    return created


def _migrate_habit_logs(conn: sqlite3.Connection) -> bool:
    """v6 → v7：建 ``habit_logs``（幂等）。返回是否新创建了表。"""
    if "habit_logs" in _table_names(conn):
        return False
    conn.execute(_HABIT_LOGS_DDL)
    return True


def _migrate_learning(conn: sqlite3.Connection) -> bool:
    """v7 → v8：建 ``learning_logs`` / ``review_queue``（幂等）。

    返回是否本次新创建了任一表。
    """
    names = _table_names(conn)
    created = False
    if "learning_logs" not in names:
        conn.execute(_LEARNING_LOGS_DDL)
        created = True
    if "review_queue" not in names:
        conn.execute(_REVIEW_QUEUE_DDL)
        created = True
    return created


def _migrate_nutrition(conn: sqlite3.Connection) -> bool:
    """v8 → v9：建 ``nutrition_items``（幂等）。返回是否新创建了表。"""
    if "nutrition_items" in _table_names(conn):
        return False
    conn.execute(_NUTRITION_ITEMS_DDL)
    return True


def _migrate_promises(conn: sqlite3.Connection) -> bool:
    """v9 → v10：建 ``promises``（幂等）。返回是否新创建了表。"""
    if "promises" in _table_names(conn):
        return False
    conn.execute(_PROMISES_DDL)
    return True


def _migrate_clickup_done(conn: sqlite3.Connection) -> bool:
    """v10 → v11：建 ``clickup_done``（幂等）。返回是否新创建了表。"""
    if "clickup_done" in _table_names(conn):
        return False
    conn.execute(_CLICKUP_DONE_DDL)
    return True


def _migrate_data_sources(conn: sqlite3.Connection) -> bool:
    """v12 → v13：建 ``data_sources``（幂等）。"""
    if "data_sources" in _table_names(conn):
        return False
    conn.execute(_DATA_SOURCES_DDL)
    return True


def _migrate_import_log(conn: sqlite3.Connection) -> bool:
    """v13 → v14：建 ``import_log``（幂等）。"""
    if "import_log" in _table_names(conn):
        return False
    conn.execute(_IMPORT_LOG_DDL)
    return True


def _migrate_app_usage(conn: sqlite3.Connection) -> bool:
    """v14 → v15：建 ``app_usage``（幂等）。"""
    if "app_usage" in _table_names(conn):
        return False
    conn.execute(_APP_USAGE_DDL)
    return True


def _migrate_experiments(conn: sqlite3.Connection) -> bool:
    """v16 → v17：建 ``experiments``（幂等）。"""
    if "experiments" in _table_names(conn):
        return False
    conn.execute(_EXPERIMENTS_DDL)
    return True


def _migrate_learning_cards(conn: sqlite3.Connection) -> bool:
    """v18 → v19：建 ``learning_cards`` / ``card_reviews``（幂等）。

    返回是否本次新创建了任一表。
    """
    names = _table_names(conn)
    created = False
    if "learning_cards" not in names:
        conn.execute(_LEARNING_CARDS_DDL)
        created = True
    if "card_reviews" not in names:
        conn.execute(_CARD_REVIEWS_DDL)
        created = True
    return created


def _migrate_finance(conn: sqlite3.Connection) -> bool:
    """v19 → v20：建财务四表（幂等）。返回是否本次新创建了任一表。"""
    names = _table_names(conn)
    created = False
    for tname, ddl in (
        ("fin_transactions", _FIN_TRANSACTIONS_DDL),
        ("fin_txn_overrides", _FIN_TXN_OVERRIDES_DDL),
        ("fin_balance_snapshots", _FIN_BALANCE_SNAPSHOTS_DDL),
        ("fin_budgets", _FIN_BUDGETS_DDL),
    ):
        if tname not in names:
            conn.execute(ddl)
            created = True
    return created


def _migrate_media_details(conn: sqlite3.Connection) -> bool:
    """v20 → v21：补齐 nutrition_items 新列 + 建照片资产与细粒度明细四表（幂等）。"""
    names = _table_names(conn)
    if "nutrition_items" in names:
        ncols = _table_columns(conn, "nutrition_items")
        for col_name, ddl in _ADD_NUTRITION_COLUMNS:
            if col_name not in ncols:
                conn.execute(ddl)
    created = False
    for tname, ddl in (
        ("screen_hourly", _SCREEN_HOURLY_DDL),
        ("cardio_rides", _CARDIO_RIDES_DDL),
        ("inbody_reports", _INBODY_REPORTS_DDL),
        ("media_assets", _MEDIA_ASSETS_DDL),
    ):
        if tname not in names:
            conn.execute(ddl)
            created = True
    return created


def migrate(conn: sqlite3.Connection, *, verbose: bool = False) -> dict:
    """执行全部增量迁移（幂等）。返回本次迁移动作摘要。

    顺序：补列 -> 建表 -> 重建 personal_tracks -> body_metrics ->
    training_* -> habit_logs -> learning_* -> nutrition_items -> 建索引 -> 记录版本。

    ⚠️ 「XX 表是否本次新建」一律**以迁移开始前的表快照**为准，不信各
    ``_migrate_*`` 的返回值：``_migrate_exercise_src_check`` 重建 daily_reviews 时
    会 ``_exec_schema`` 执行**整份** schema.sql，把后面所有表一并建掉 ——
    于是 ``_migrate_clickup_done`` 看到表已存在、返回 False，而它明明是刚建的。
    （v10→v11 实测踩到：表建了、标志说没建。）
    """
    version_before = conn.execute("PRAGMA user_version").fetchone()[0]
    before_tables = _table_names(conn)
    if version_before >= SCHEMA_VERSION and "daily_reviews" in before_tables:
        if verbose:
            print(f"  schema 版本: {version_before}（已是最新，跳过迁移）")
        return {
            "version_before": version_before,
            "version_after": SCHEMA_VERSION,
            "tracks_migrated": 0,
            "columns_dropped": [],
            "body_metrics_created": False,
            "training_created": False,
            "habit_logs_created": False,
            "learning_created": False,
            "nutrition_created": False,
            "promises_created": False,
            "clickup_done_created": False,
            "data_sources_created": False,
            "import_log_created": False,
            "app_usage_created": False,
            "experiments_created": False,
            "learning_cards_created": False,
            "finance_created": False,
            "media_details_created": False,
        }
    _migrate_daily_reviews(conn)
    rebuilt = _migrate_exercise_src_check(conn)
    # 断点续迁恢复的旧表可能缺列（如 exercise_src），补列是幂等的，再跑一次
    _migrate_daily_reviews(conn)
    tracks_rows = _migrate_personal_tracks(conn)
    _migrate_body_metrics(conn)
    _migrate_training(conn)
    _migrate_habit_logs(conn)
    _migrate_learning(conn)
    _migrate_nutrition(conn)
    _migrate_promises(conn)
    _migrate_clickup_done(conn)
    _migrate_data_sources(conn)
    _migrate_import_log(conn)
    _migrate_app_usage(conn)
    _migrate_experiments(conn)
    _migrate_learning_cards(conn)
    _migrate_finance(conn)
    _migrate_media_details(conn)
    body_created = "body_metrics" not in before_tables
    training_created = "training_sessions" not in before_tables
    habits_created = "habit_logs" not in before_tables
    learning_created = "learning_logs" not in before_tables
    nutrition_created = "nutrition_items" not in before_tables
    promises_created = "promises" not in before_tables
    clickup_done_created = "clickup_done" not in before_tables
    data_sources_created = "data_sources" not in before_tables
    import_log_created = "import_log" not in before_tables
    app_usage_created = "app_usage" not in before_tables
    experiments_created = "experiments" not in before_tables
    learning_cards_created = "learning_cards" not in before_tables
    finance_created = "fin_transactions" not in before_tables
    media_details_created = "media_assets" not in before_tables
    _create_indexes(conn)
    conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    if verbose:
        print(f"  schema 版本: {version_before} -> {SCHEMA_VERSION}")
        if rebuilt:
            print("  daily_reviews 重建: exercise_src 约束放行 'zero'")
            if isinstance(rebuilt, list):
                print(f"  ⚠️ 遗留列未入新 schema（数据仅存备份）: {', '.join(rebuilt)}")
        if tracks_rows:
            print(f"  personal_tracks 归一化: {tracks_rows} 条规范记录")
        if body_created:
            print("  body_metrics: 新建体征表（v5）")
        if training_created:
            print("  training_sessions/items: 新建训练表（v6）")
        if habits_created:
            print("  habit_logs: 新建行为习惯表（v7）")
        if learning_created:
            print("  learning_logs/review_queue: 新建学习表（v8）")
        if nutrition_created:
            print("  nutrition_items: 新建食物明细表（v9）")
        if promises_created:
            print("  promises: 新建承诺表（v10）")
        if clickup_done_created:
            print("  clickup_done: 新建 ClickUp 完成任务快照表（v11）")
        if data_sources_created:
            print("  data_sources: 新建客观字段来源标记表（v13）")
        if import_log_created:
            print("  import_log: 新建导入文件去重日志（v14）")
        if app_usage_created:
            print("  app_usage: 新建按应用屏幕使用明细表（v15）")
        if experiments_created:
            print("  experiments: 新建行为实验表（v17）")
        if learning_cards_created:
            print("  learning_cards/card_reviews: 新建卡片间隔重复表（v19）")
        if finance_created:
            print("  fin_transactions/...: 新建个人财务四表（v20）")
        if media_details_created:
            print("  media_assets/screen_hourly/cardio_rides/inbody_reports: 新建照片资产与细粒度明细四表（v21）")
    return {
        "version_before": version_before,
        "version_after": SCHEMA_VERSION,
        "tracks_migrated": tracks_rows,
        "columns_dropped": rebuilt,
        "body_metrics_created": body_created,
        "training_created": training_created,
        "habit_logs_created": habits_created,
        "learning_created": learning_created,
        "nutrition_created": nutrition_created,
        "promises_created": promises_created,
        "clickup_done_created": clickup_done_created,
        "data_sources_created": data_sources_created,
        "import_log_created": import_log_created,
        "app_usage_created": app_usage_created,
        "experiments_created": experiments_created,
        "learning_cards_created": learning_cards_created,
        "finance_created": finance_created,
        "media_details_created": media_details_created,
    }


# ---------------------------------------------------------------------------
# 连接 / 建表
# ---------------------------------------------------------------------------

SQLITE_BUSY_TIMEOUT_MS = 5000


def _is_busy_error(exc: sqlite3.OperationalError) -> bool:
    msg = str(exc).lower()
    return "locked" in msg or "busy" in msg


def run_with_retry(
    fn,
    *,
    retries: int = 5,
    base_delay_s: float = 0.05,
) -> Any:
    """对瞬态 SQLite ``locked`` / ``busy`` 错误做指数退避重试（B5）。"""
    import random
    import time

    attempt = 0
    while True:
        try:
            return fn()
        except sqlite3.OperationalError as e:
            if not _is_busy_error(e) or attempt >= retries:
                raise
            delay = base_delay_s * (2 ** attempt) + random.uniform(0, base_delay_s)
            time.sleep(delay)
            attempt += 1


def write_transaction(
    conn: sqlite3.Connection,
    fn,
    *,
    retries: int = 5,
    base_delay_s: float = 0.05,
) -> Any:
    """以 ``BEGIN IMMEDIATE`` 事务执行写操作并在 ``locked/busy`` 时退避重试，避免 WAL 升级死锁。"""
    def _once() -> Any:
        conn.execute("BEGIN IMMEDIATE")
        try:
            res = fn(conn)
            conn.commit()
            return res
        except Exception:
            if conn.in_transaction:
                conn.rollback()
            raise

    return run_with_retry(_once, retries=retries, base_delay_s=base_delay_s)


def get_conn(db_path: str | None = None) -> sqlite3.Connection:
    """打开数据库连接（row_factory=sqlite3.Row，启用 WAL + busy_timeout）。

    :param db_path: 指定数据库文件；省略则用 config.DB_PATH。
    """
    target = db_path or DB_PATH
    conn = sqlite3.connect(target, timeout=SQLITE_BUSY_TIMEOUT_MS / 1000.0)
    conn.row_factory = sqlite3.Row
    conn.execute(f"PRAGMA busy_timeout = {SQLITE_BUSY_TIMEOUT_MS}")
    conn.execute("PRAGMA foreign_keys = ON")
    if target != ":memory:":
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
    return conn


def open_search_db(path: str | None = None) -> sqlite3.Connection:
    """打开/创建全文检索旁路库（``local/search.db``）；**唯一**允许的第二处 connect 入口。

    与主库分离，可随时删除重建；不参与 ``SCHEMA_VERSION``。
    """
    target = path or SEARCH_DB_PATH
    if target != ":memory:":
        parent = os.path.dirname(os.path.abspath(target))
        if parent:
            os.makedirs(parent, exist_ok=True)
    return get_conn(target)


@contextlib.contextmanager
def open_db(
    db_path: str | None = None,
    *,
    init: bool = False,
    backup_source: str | None = None,
) -> Iterator[sqlite3.Connection]:
    """统一 SQLite 上下文管理器：确保 WAL/busy_timeout/foreign_keys 与退出关闭。

    传 ``backup_source`` 时在写库前自动做一次 SQLite 在线备份快照（B1）。
    """
    if backup_source:
        snapshot_database(db_path, source=backup_source)
    conn = init_db(db_path) if init else get_conn(db_path)
    try:
        yield conn
    finally:
        conn.close()


@contextlib.contextmanager
def open_readonly_db(db_path: str | None = None) -> Iterator[sqlite3.Connection]:
    """只读 SQLite 上下文管理器（Web API / 只读查询专用）。"""
    conn = get_readonly_conn(db_path)
    try:
        yield conn
    finally:
        conn.close()


def get_readonly_conn(db_path: str | None = None) -> sqlite3.Connection:
    """只读连接（Web API 专用）：URI ``mode=ro`` + ``PRAGMA query_only``。

    库文件不存在时抛 ``FileNotFoundError``（不会像 ``get_conn`` 那样顺手建一个空库）。
    任何写语句都会被 SQLite 拒绝（``attempt to write a readonly database``）。
    """
    import os
    from pathlib import Path

    path = os.path.abspath(db_path or DB_PATH)
    if not os.path.isfile(path):
        raise FileNotFoundError(f"数据库不存在：{os.path.basename(path)}")
    conn = sqlite3.connect(Path(path).as_uri() + "?mode=ro", uri=True, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 5000")
    conn.execute("PRAGMA query_only = ON")
    return conn


def init_db(db_path: str | None = None, schema_path: str | None = None,
            *, migrate_legacy: bool = True, verbose: bool = False) -> sqlite3.Connection:
    """建表 + 增量迁移。schema 默认读取 config.SCHEMA_PATH。

    :param db_path: 指定数据库文件；省略则用 config.DB_PATH。
    :param schema_path: 指定建表脚本；省略则用 config.SCHEMA_PATH。
    :param migrate_legacy: 是否对老库执行结构迁移（默认 True；测试可关闭）。
    """
    schema_path = schema_path or SCHEMA_PATH
    conn = get_conn(db_path)
    if migrate_legacy:
        ver = conn.execute("PRAGMA user_version").fetchone()[0]
        if ver >= SCHEMA_VERSION and "daily_reviews" in _table_names(conn):
            return conn
        # 先补列、再建表/建索引：老库可能缺少新列，而索引可能引用它们。
        # 表不存在时 PRAGMA 返回空集，补列自动跳过，因此对全新库也安全。
        _migrate_daily_reviews(conn)
    with open(schema_path, encoding="utf-8") as f:
        conn.executescript(f.read())
    if migrate_legacy:
        migrate(conn, verbose=verbose)
    conn.commit()
    return conn


# ---------------------------------------------------------------------------
# 写入
# ---------------------------------------------------------------------------

def _upsert_sql(overwrite: bool) -> str:
    """生成 upsert 语句。

    overwrite=False（默认）：新值为 None 时保留旧值，防止误擦已有数据。
    overwrite=True：整行覆盖。
    """
    if overwrite:
        assigns = [f"{c}=excluded.{c}" for c in COLUMNS if c != "date"]
    else:
        assigns = [
            f"{c}=excluded.{c}" if c in _ALWAYS_OVERWRITE
            else f"{c}=COALESCE(excluded.{c}, daily_reviews.{c})"
            for c in COLUMNS if c != "date"
        ]
    return (
        f"INSERT INTO daily_reviews ({', '.join(COLUMNS)}) "
        f"VALUES ({', '.join(['?'] * len(COLUMNS))}) "
        f"ON CONFLICT(date) DO UPDATE SET {', '.join(assigns)}"
    )


def upsert(conn: sqlite3.Connection, row: dict, *, overwrite: bool = False) -> None:
    """按 date 主键写入或更新一行。row 必须含 date。

    自动补 iso_week / month / ingested_at（缺失时）。
    默认**不擦除**库中已有值（新值为 None 时保留旧值）；
    需要真正清空某字段时传 ``overwrite=True``。
    """
    data = dict(row)
    if "iso_week" not in data or data["iso_week"] is None:
        d = datetime.strptime(data["date"], "%Y-%m-%d")
        data["iso_week"] = d.isocalendar()[1]
        data["month"] = d.year * 100 + d.month
    data.setdefault("ingested_at", datetime.now().isoformat(timespec="seconds"))
    conn.execute(_upsert_sql(overwrite), [data.get(c) for c in COLUMNS])


def _upsert_body_sql(overwrite: bool) -> str:
    """生成 body_metrics upsert。默认 COALESCE 保护用户填报值。"""
    if overwrite:
        assigns = [f"{c}=excluded.{c}" for c in BODY_COLUMNS if c != "date"]
    else:
        assigns = [
            f"{c}=excluded.{c}" if c in _BODY_ALWAYS_OVERWRITE
            else f"{c}=COALESCE(excluded.{c}, body_metrics.{c})"
            for c in BODY_COLUMNS if c != "date"
        ]
    return (
        f"INSERT INTO body_metrics ({', '.join(BODY_COLUMNS)}) "
        f"VALUES ({', '.join(['?'] * len(BODY_COLUMNS))}) "
        f"ON CONFLICT(date) DO UPDATE SET {', '.join(assigns)}"
    )


def upsert_body_metrics(conn: sqlite3.Connection, row: dict,
                        *, overwrite: bool = False) -> None:
    """按 date 主键写入或更新一条体征。row 必须含 date。

    默认**不擦除**库中已有值（新值为 None 时保留旧值），与 ``upsert`` 一致；
    需要真正清空时传 ``overwrite=True``。
    """
    if not row.get("date"):
        raise ValueError("body_metrics upsert 需要 date")
    conn.execute(
        _upsert_body_sql(overwrite),
        [row.get(c) for c in BODY_COLUMNS],
    )


def load_body_metrics(
    conn: sqlite3.Connection,
    *,
    start: str | None = None,
    end: str | None = None,
) -> list:
    """按日期升序返回体征行；可选用 ``start`` / ``end``（含端点）过滤。"""
    clauses: list[str] = []
    params: list[str] = []
    if start is not None:
        clauses.append("date >= ?")
        params.append(start)
    if end is not None:
        clauses.append("date <= ?")
        params.append(end)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    cur = conn.execute(
        f"SELECT * FROM body_metrics {where} ORDER BY date ASC", params
    )
    return cur.fetchall()


def upsert_training(
    conn: sqlite3.Connection,
    session: dict,
    items: list[dict],
    *,
    overwrite: bool = False,
) -> None:
    """写入一堂训练课及其动作明细。

    ``session`` 必须含 ``date`` / ``session_key``。默认 COALESCE 保护 session
    的用户填报字段；``items`` 对该 ``(date, session_key)`` **整表替换**
    （以 md 为权威，保证可重建），避免陈旧动作残留。
    """
    date = session.get("date")
    sk = session.get("session_key") or "main"
    if not date:
        raise ValueError("training upsert 需要 date")
    row = {
        "date": date,
        "session_key": sk,
        "plan_name": session.get("plan_name"),
        "src": session.get("src"),
        "total_min": session.get("total_min"),
        "note": session.get("note"),
    }
    if overwrite:
        assigns = [f"{c}=excluded.{c}" for c in SESSION_COLUMNS
                   if c not in ("date", "session_key")]
    else:
        assigns = [
            f"{c}=COALESCE(excluded.{c}, training_sessions.{c})"
            for c in SESSION_COLUMNS if c not in ("date", "session_key")
        ]
    sql = (
        f"INSERT INTO training_sessions ({', '.join(SESSION_COLUMNS)}) "
        f"VALUES ({', '.join(['?'] * len(SESSION_COLUMNS))}) "
        f"ON CONFLICT(date, session_key) DO UPDATE SET {', '.join(assigns)}"
    )
    conn.execute(sql, [row.get(c) for c in SESSION_COLUMNS])

    # 明细：先删后插，保证与源 md 一致
    conn.execute(
        "DELETE FROM training_items WHERE date=? AND session_key=?",
        (date, sk),
    )
    rows_to_insert = [
        [
            date, sk, key,
            it.get("item") or key,
            it.get("sets"), it.get("reps"),
            it.get("minutes"), it.get("load_kg"),
        ]
        for it in items
        if (key := it.get("item_key"))
    ]
    if rows_to_insert:
        conn.executemany(
            f"INSERT INTO training_items ({', '.join(ITEM_COLUMNS)}) "
            f"VALUES ({', '.join(['?'] * len(ITEM_COLUMNS))})",
            rows_to_insert,
        )


def load_training(
    conn: sqlite3.Connection,
    *,
    start: str | None = None,
    end: str | None = None,
    date: str | None = None,
) -> dict:
    """加载训练课 + 明细。

    返回 ``{"sessions": [...], "items": [...]}``，均按 date / session_key 升序。
    ``date`` 与 ``start``/``end`` 互斥优先用 ``date``。
    """
    clauses: list[str] = []
    params: list[str] = []
    if date is not None:
        clauses.append("date = ?")
        params.append(date)
    else:
        if start is not None:
            clauses.append("date >= ?")
            params.append(start)
        if end is not None:
            clauses.append("date <= ?")
            params.append(end)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    sessions = conn.execute(
        f"SELECT * FROM training_sessions {where} "
        "ORDER BY date ASC, session_key ASC",
        params,
    ).fetchall()
    items = conn.execute(
        f"SELECT * FROM training_items {where} "
        "ORDER BY date ASC, session_key ASC, item_key ASC",
        params,
    ).fetchall()
    return {"sessions": sessions, "items": items}


def upsert_habit_log(conn: sqlite3.Connection, row: dict,
                     *, overwrite: bool = False) -> None:
    """按 ``(date, habit_key)`` 写入行为习惯快照。

    默认**不改写已有 ``done``**（幂等：重复同步不翻转完成态）；
    传 ``overwrite=True`` 时 ``done`` 跟新值走。
    """
    date = row.get("date")
    habit_key = row.get("habit_key")
    if not date or not habit_key:
        raise ValueError("habit_logs upsert 需要 date 与 habit_key")
    done_assign = (
        "excluded.done" if overwrite
        else "COALESCE(habit_logs.done, excluded.done)"
    )
    sql = f"""
        INSERT INTO habit_logs (date, habit_key, category, item, done, src, note)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(date, habit_key) DO UPDATE SET
            category=excluded.category,
            item=excluded.item,
            done={done_assign},
            src=COALESCE(excluded.src, habit_logs.src),
            note=COALESCE(excluded.note, habit_logs.note)
    """
    conn.execute(sql, (
        date,
        habit_key,
        row.get("category") or "行为习惯",
        row.get("item") or habit_key,
        row.get("done"),
        row.get("src"),
        row.get("note"),
    ))


def load_habit_logs(
    conn: sqlite3.Connection,
    *,
    start: str | None = None,
    end: str | None = None,
    date: str | None = None,
    habit_key: str | None = None,
) -> list:
    """按日期 / habit_key 升序返回习惯日志；可选用区间或单日过滤。"""
    clauses: list[str] = []
    params: list[str] = []
    if date is not None:
        clauses.append("date = ?")
        params.append(date)
    else:
        if start is not None:
            clauses.append("date >= ?")
            params.append(start)
        if end is not None:
            clauses.append("date <= ?")
            params.append(end)
    if habit_key is not None:
        clauses.append("habit_key = ?")
        params.append(habit_key)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    return conn.execute(
        f"SELECT * FROM habit_logs {where} ORDER BY date ASC, habit_key ASC",
        params,
    ).fetchall()


def upsert_learning_log(conn: sqlite3.Connection, row: dict,
                        *, overwrite: bool = False) -> None:
    """按 ``(date, topic_key)`` 写入学习记录。

    默认 COALESCE 保护用户填报字段；``overwrite=True`` 时全覆盖。
    """
    date = row.get("date")
    topic_key = row.get("topic_key")
    if not date or not topic_key:
        raise ValueError("learning_logs upsert 需要 date 与 topic_key")
    if overwrite:
        assigns = (
            "topic=excluded.topic, minutes=excluded.minutes, "
            "src=excluded.src, artifact=excluded.artifact"
        )
    else:
        assigns = (
            "topic=COALESCE(excluded.topic, learning_logs.topic), "
            "minutes=COALESCE(excluded.minutes, learning_logs.minutes), "
            "src=COALESCE(excluded.src, learning_logs.src), "
            "artifact=COALESCE(excluded.artifact, learning_logs.artifact)"
        )
    sql = f"""
        INSERT INTO learning_logs (date, topic_key, topic, minutes, src, artifact)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(date, topic_key) DO UPDATE SET {assigns}
    """
    conn.execute(sql, (
        date,
        topic_key,
        row.get("topic") or topic_key,
        row.get("minutes"),
        row.get("src"),
        row.get("artifact"),
    ))


def load_learning_logs(
    conn: sqlite3.Connection,
    *,
    start: str | None = None,
    end: str | None = None,
    date: str | None = None,
    topic_key: str | None = None,
) -> list:
    """按日期 / topic_key 升序返回学习记录。"""
    clauses: list[str] = []
    params: list[str] = []
    if date is not None:
        clauses.append("date = ?")
        params.append(date)
    else:
        if start is not None:
            clauses.append("date >= ?")
            params.append(start)
        if end is not None:
            clauses.append("date <= ?")
            params.append(end)
    if topic_key is not None:
        clauses.append("topic_key = ?")
        params.append(topic_key)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    return conn.execute(
        f"SELECT * FROM learning_logs {where} "
        "ORDER BY date ASC, topic_key ASC",
        params,
    ).fetchall()


def replace_nutrition_items(
    conn: sqlite3.Connection, date_str: str, items: list[dict]
) -> dict:
    """按日整体替换食物明细（先删后插）。

    ``nutrition_items`` 的权威是**源 md**，且没有天然主键 —— 因此写入语义是
    「该日明细 = md 里那张表」，删干净再插，保证从 md 100% 可重建、
    且重跑 ingest 不残留已删除的行（幂等）。

    返回 ``{"deleted": n, "inserted": m}``，便于 ingest 打印与测试断言。
    """
    if not date_str:
        raise ValueError("replace_nutrition_items 需要 date")

    accepted: list[dict] = []
    for row in items or []:
        desc = str(row.get("item") or row.get("desc") or "").strip()
        if not desc:
            continue  # 空行 / 已删掉的行
        accepted.append({**row, "item": desc})

    cur = conn.execute("DELETE FROM nutrition_items WHERE date = ?", (date_str,))
    deleted = cur.rowcount if cur.rowcount and cur.rowcount > 0 else 0

    if accepted:
        conn.executemany(
            "INSERT INTO nutrition_items "
            "(date, seq, meal, item, kcal, protein_g, carb_g, fat_g, amount_text, eaten_at, note) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    date_str,
                    seq,
                    row.get("meal") or "other",
                    row["item"],
                    row.get("kcal"),
                    row.get("protein_g"),
                    row.get("carb_g"),
                    row.get("fat_g"),
                    row.get("amount_text"),
                    row.get("eaten_at"),
                    row.get("note"),
                )
                for seq, row in enumerate(accepted)
            ],
        )
    return {"deleted": deleted, "inserted": len(accepted)}


def load_nutrition_items(
    conn: sqlite3.Connection,
    *,
    date: str | None = None,
    start: str | None = None,
    end: str | None = None,
) -> list:
    """按 ``(date, seq)`` 升序返回食物明细。"""
    clauses: list[str] = []
    params: list[str] = []
    if date is not None:
        clauses.append("date = ?")
        params.append(date)
    else:
        if start is not None:
            clauses.append("date >= ?")
            params.append(start)
        if end is not None:
            clauses.append("date <= ?")
            params.append(end)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    return conn.execute(
        f"SELECT * FROM nutrition_items {where} ORDER BY date ASC, seq ASC",
        params,
    ).fetchall()


def count_nutrition_days(conn: sqlite3.Connection) -> int:
    """有明细的不同日期数（doctor / 报告用）。"""
    row = conn.execute(
        "SELECT COUNT(DISTINCT date) FROM nutrition_items"
    ).fetchone()
    return int(row[0]) if row and row[0] else 0


def replace_promises(
    conn: sqlite3.Connection, date_str: str, by_kind: dict[str, list[dict]]
) -> dict:
    """按 ``(date, kind)`` 整体替换承诺（先删后插）。

    只处理 ``by_kind`` 里**出现过的** kind —— 某天 md 里删掉了「明日 Top 3」
    整段时，该 kind 不出现在字典里，库里旧行保持不动（同食物明细的两种「空」）。

    每个元素形如 ``{"text": "...", "bucket": "learn"}``；``seq`` 由列表顺序生成，
    保证「从 md 100% 可重建」。

    返回 ``{kind: {"deleted": n, "inserted": m}}``。
    """
    if not date_str:
        raise ValueError("replace_promises 需要 date")

    out: dict[str, dict] = {}
    for kind, items in (by_kind or {}).items():
        cur = conn.execute(
            "DELETE FROM promises WHERE date = ? AND kind = ?", (date_str, kind)
        )
        deleted = cur.rowcount if cur.rowcount and cur.rowcount > 0 else 0
        rows = [
            (date_str, kind, seq, str(it["text"]), it.get("bucket"))
            for seq, it in enumerate(items or [])
            if str(it.get("text") or "").strip()
        ]
        if rows:
            conn.executemany(
                "INSERT INTO promises (date, kind, seq, text, bucket) "
                "VALUES (?, ?, ?, ?, ?)",
                rows,
            )
        out[kind] = {"deleted": deleted, "inserted": len(rows)}
    return out


def load_promises(
    conn: sqlite3.Connection,
    *,
    date: str | None = None,
    start: str | None = None,
    end: str | None = None,
    kind: str | None = None,
) -> list:
    """按 ``(date, kind, seq)`` 升序返回承诺。"""
    clauses: list[str] = []
    params: list[str] = []
    if date is not None:
        clauses.append("date = ?")
        params.append(date)
    else:
        if start is not None:
            clauses.append("date >= ?")
            params.append(start)
        if end is not None:
            clauses.append("date <= ?")
            params.append(end)
    if kind is not None:
        clauses.append("kind = ?")
        params.append(kind)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    return conn.execute(
        f"SELECT * FROM promises {where} ORDER BY date ASC, kind ASC, seq ASC",
        params,
    ).fetchall()


def count_promise_days(conn: sqlite3.Connection) -> int:
    """有承诺记录的不同日期数（doctor / 报告用）。"""
    row = conn.execute("SELECT COUNT(DISTINCT date) FROM promises").fetchone()
    return int(row[0]) if row and row[0] else 0


def upsert_review_queue(conn: sqlite3.Connection, row: dict) -> None:
    """写入 / 覆盖一条复习队列（按 topic_key）。通常由 ``rebuild_review_queue`` 调用。"""
    topic_key = row.get("topic_key")
    if not topic_key:
        raise ValueError("review_queue upsert 需要 topic_key")
    conn.execute(
        """
        INSERT INTO review_queue (topic_key, topic, stage, due_date, last_seen, note)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(topic_key) DO UPDATE SET
            topic=excluded.topic,
            stage=excluded.stage,
            due_date=excluded.due_date,
            last_seen=excluded.last_seen,
            note=excluded.note
        """,
        (
            topic_key,
            row.get("topic") or topic_key,
            int(row.get("stage") or 0),
            row["due_date"],
            row.get("last_seen"),
            row.get("note"),
        ),
    )


def load_review_queue(
    conn: sqlite3.Connection,
    *,
    due_on_or_before: str | None = None,
) -> list:
    """返回复习队列；可选只取 ``due_date <= due_on_or_before``。"""
    if due_on_or_before is not None:
        return conn.execute(
            "SELECT * FROM review_queue WHERE due_date <= ? "
            "ORDER BY due_date ASC, topic_key ASC",
            (due_on_or_before,),
        ).fetchall()
    return conn.execute(
        "SELECT * FROM review_queue ORDER BY due_date ASC, topic_key ASC"
    ).fetchall()


def rebuild_review_queue(conn: sqlite3.Connection) -> int:
    """从 ``learning_logs`` 完全重建 ``review_queue``（硬验收：删表后重建 0 差异）。

    返回写入行数。``note`` 恒为 NULL。
    """
    from ..core.learning import build_queue

    logs = [dict(r) for r in load_learning_logs(conn)]
    queue = build_queue(logs)
    conn.execute("DELETE FROM review_queue")
    for entry in queue:
        upsert_review_queue(conn, entry)
    return len(queue)


def upsert_personal_track(conn: sqlite3.Connection, date: str, track_key: str,
                          category: str, item_key: str, item: str,
                          done: int, note: str | None = None,
                          *, overwrite: bool = False) -> None:
    """写入/更新一条个人定制打卡（按 date + track_key 主键）。

    ``track_key`` 为归一化后的规范 ID（见 tracks 模块），保证同一规范项
    不会因为手写差异而裂成多条。
    """
    done_assign = "excluded.done" if overwrite else "COALESCE(excluded.done, personal_tracks.done)"
    sql = f"""
        INSERT INTO personal_tracks (date, track_key, category, item_key, item, done, note)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(date, track_key) DO UPDATE SET
            category=excluded.category,
            item_key=excluded.item_key,
            item=excluded.item,
            done={done_assign},
            note=COALESCE(excluded.note, personal_tracks.note)
    """
    conn.execute(sql, (date, track_key, category, item_key, item, done, note))


# ---------------------------------------------------------------------------
# 查询
# ---------------------------------------------------------------------------

def prune_personal_tracks(conn: sqlite3.Connection, date: str,
                          keep_keys: set[str]) -> list[str]:
    """删除某日期下、track_key 不在 ``keep_keys`` 里的打卡行。

    **用途**：md 是打卡的唯一来源，但 ``upsert_personal_track`` 只增不删 ——
    当源文本的规范 ID 发生变化（例如 Move Free 从「无时段」变成挂在午/晚小节，
    ``movefree`` → ``movefree@noon`` + ``movefree@evening``），旧键会永久留在
    库里，让同一剂量被重复计入依从率。本函数做「以源文本为准」的对账删除。

    返回被删除的 track_key 列表。调用方需先确认该日期的打卡章节确实解析到了
    （见 ``parse.has_tracks_section``），否则会把「解析不到」误判成「已删除」。
    """
    keys = {r[0] for r in conn.execute(
        "SELECT track_key FROM personal_tracks WHERE date=?", (date,)
    )}
    stale = sorted(keys - keep_keys)
    if stale:
        conn.executemany(
            "DELETE FROM personal_tracks WHERE date=? AND track_key=?",
            [(date, k) for k in stale],
        )
    return stale


def fetch_all(conn: sqlite3.Connection, order: str = "date ASC") -> list:
    """返回全部行（按 order 排序）。order 限定为「列名 [ASC|DESC]」。"""
    col, _, direction = order.partition(" ")
    direction = direction.strip().upper() or "ASC"
    if col not in COLUMNS or direction not in ("ASC", "DESC"):
        raise ValueError(f"非法排序参数: {order!r}（仅支持数据表列名 + ASC/DESC）")
    cur = conn.execute(f"SELECT * FROM daily_reviews ORDER BY {col} {direction}")
    return cur.fetchall()


def count(conn: sqlite3.Connection) -> int:
    """返回表中行数。"""
    return conn.execute("SELECT COUNT(*) FROM daily_reviews").fetchone()[0]


def count_tracks(conn: sqlite3.Connection) -> int:
    """返回个人打卡表行数。"""
    return conn.execute("SELECT COUNT(*) FROM personal_tracks").fetchone()[0]


# ---------------------------------------------------------------------------
# ClickUp 完成任务快照（v11 / D2）
# ---------------------------------------------------------------------------


def replace_clickup_days(
    conn: sqlite3.Connection, rows_by_date: dict[str, list[dict]]
) -> dict:
    """按 ``date`` 整体替换某天的 ClickUp 完成任务（先删后插）。

    为什么是「按整天替换」而不是 upsert：ClickUp 里任务可以被取消完成、
    被改名、被移到别的 list —— upsert 会留下幽灵行。整天替换天然对齐。
    只处理 ``rows_by_date`` 里出现过的日期，没拉到的日期不动。

    每行需含 ``task_id`` / ``list_id`` / ``name``，其余可选。
    返回 ``{date: {"deleted": n, "inserted": m}}``。
    """
    out: dict[str, dict] = {}
    for date_str, items in (rows_by_date or {}).items():
        cur = conn.execute("DELETE FROM clickup_done WHERE date = ?", (date_str,))
        deleted = cur.rowcount if cur.rowcount and cur.rowcount > 0 else 0
        rows = []
        for it in items or []:
            tid = str(it.get("task_id") or "").strip()
            if not tid:
                continue
            rows.append(
                (
                    date_str,
                    tid,
                    str(it.get("list_id") or ""),
                    str(it.get("name") or ""),
                    it.get("owner"),
                    it.get("minutes"),
                    it.get("subject"),
                    1 if it.get("is_self") else 0,
                    it.get("status"),
                )
            )
        if rows:
            conn.executemany(
                "INSERT INTO clickup_done "
                "(date, task_id, list_id, name, owner, minutes, subject, is_self, status) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                rows,
            )
        out[date_str] = {"deleted": deleted, "inserted": len(rows)}
    return out


def load_clickup_done(
    conn: sqlite3.Connection,
    *,
    date: str | None = None,
    dates: list[str] | None = None,
    start: str | None = None,
    end: str | None = None,
) -> list:
    """按日期升序返回完成任务快照。``dates`` 是精确点集，``start``/``end`` 是区间。"""
    if date is not None:
        return conn.execute(
            "SELECT * FROM clickup_done WHERE date = ? ORDER BY task_id", (date,)
        ).fetchall()
    if dates:
        marks = ",".join("?" * len(dates))
        return conn.execute(
            f"SELECT * FROM clickup_done WHERE date IN ({marks}) "
            "ORDER BY date ASC, task_id ASC",
            list(dates),
        ).fetchall()
    clauses: list[str] = []
    params: list[str] = []
    if start is not None:
        clauses.append("date >= ?")
        params.append(start)
    if end is not None:
        clauses.append("date <= ?")
        params.append(end)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    return conn.execute(
        f"SELECT * FROM clickup_done {where} ORDER BY date ASC, task_id ASC", params
    ).fetchall()


def clickup_self_day(conn: sqlite3.Connection, date_str: str) -> dict:
    """某日本人完成记录的存在性汇总（**不求和使用**）。

    返回 ``{"count": n, "max_minutes": m}``；``count == 0`` 表示那天在 ClickUp
    里没有本人记录 —— 可能是没填，**不等于没工作**。

    为什么不求和：任务名里的工时是任务级估算，一天多条会重叠
    （实测 2026-10-13 十条合计 57h）。合计值只能人工看，不能当判定依据。
    """
    row = conn.execute(
        "SELECT COUNT(*) AS n, MAX(minutes) AS m FROM clickup_done "
        "WHERE date = ? AND is_self = 1",
        (date_str,),
    ).fetchone()
    n = int(row["n"] or 0) if row else 0
    return {"count": n, "max_minutes": float(row["m"]) if row and row["m"] is not None else None}


def count_clickup_days(conn: sqlite3.Connection) -> int:
    """有 ClickUp 完成记录的不同日期数。"""
    row = conn.execute("SELECT COUNT(DISTINCT date) FROM clickup_done").fetchone()
    return int(row[0]) if row and row[0] else 0


def fetch_by_date(conn: sqlite3.Connection, date_str: str) -> sqlite3.Row | None:
    """按主键查单日复盘行（避免全表 fetch_all 过滤）。"""
    return conn.execute(
        "SELECT * FROM daily_reviews WHERE date = ?", (date_str,)
    ).fetchone()


def backup_database(src_path: str, dst_path: str) -> None:
    """使用 SQLite 在线备份 API（WAL 安全）把 src_path 备份到 dst_path。"""
    src = sqlite3.connect(src_path)
    try:
        dst = sqlite3.connect(dst_path)
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()


_BACKUP_NAME_RE = re.compile(r"^reviews-(\d{8}-\d{6})(?:-\d+)?-([A-Za-z0-9_-]+)\.db$")


def _sanitize_source(source: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "-", (source or "write").strip()).strip("-")
    return cleaned[:32] or "write"


def _backup_timestamp(name: str, full_path: str) -> datetime:
    m = _BACKUP_NAME_RE.match(name)
    if m:
        try:
            return datetime.strptime(m.group(1), "%Y%m%d-%H%M%S")
        except ValueError:
            pass
    import os

    return datetime.fromtimestamp(os.path.getmtime(full_path))


def list_backups(backup_dir: str | None = None) -> list[dict[str, object]]:
    """列出备份目录下所有 ``.db`` 快照（按时间降序）。"""
    import os

    d = backup_dir or BACKUP_DIR
    if not os.path.isdir(d):
        return []
    entries: list[tuple[datetime, str, str, int]] = []
    for name in os.listdir(d):
        if not name.endswith(".db"):
            continue
        full = os.path.join(d, name)
        if not os.path.isfile(full):
            continue
        ts = _backup_timestamp(name, full)
        entries.append((ts, name, full, os.path.getsize(full)))
    entries.sort(key=lambda x: (x[0], x[1]), reverse=True)
    return [
        {
            "name": name,
            "path": full,
            "size": size,
            "timestamp": ts.strftime("%Y-%m-%d %H:%M:%S"),
        }
        for ts, name, full, size in entries
    ]


def prune_backups(
    backup_dir: str | None = None,
    *,
    keep_recent: int = BACKUP_KEEP_RECENT,
    keep_weekly: bool = BACKUP_KEEP_WEEKLY,
) -> list[str]:
    """按保留策略清理旧备份（默认保留最近 14 份 + 更早的每周 1 份）。返回已删除路径列表。"""
    import os

    d = backup_dir or BACKUP_DIR
    if not os.path.isdir(d) or keep_recent < 0:
        return []
    items = list_backups(d)
    if len(items) <= keep_recent:
        return []

    kept_weeks: set[tuple[int, int]] = set()
    removed: list[str] = []
    for idx, it in enumerate(items):
        if idx < keep_recent:
            continue
        full = str(it["path"])
        name = str(it["name"])
        if keep_weekly:
            ts = _backup_timestamp(name, full)
            iso = ts.isocalendar()
            wk_key = (iso[0], iso[1])
            if wk_key not in kept_weeks:
                kept_weeks.add(wk_key)
                continue
        try:
            os.remove(full)
            removed.append(full)
        except OSError:
            pass
    return removed


def snapshot_database(
    db_path: str | None = None,
    *,
    source: str = "write",
    backup_dir: str | None = None,
    keep_recent: int = BACKUP_KEEP_RECENT,
    keep_weekly: bool = BACKUP_KEEP_WEEKLY,
) -> str | None:
    """在写库前做 SQLite 在线备份快照到 ``local/backups/`` 并执行保留清理。

    对 ``:memory:`` 或尚未建好的空库静默返回 ``None``。
    """
    import os

    src = db_path or DB_PATH
    if not src or src == ":memory:" or not os.path.isfile(src) or os.path.getsize(src) == 0:
        return None
    d = backup_dir or BACKUP_DIR
    os.makedirs(d, exist_ok=True)
    tag = _sanitize_source(source)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    dst = os.path.join(d, f"reviews-{stamp}-{tag}.db")
    backup_database(src, dst)
    if not os.path.isfile(dst) or os.path.getsize(dst) == 0:
        raise OSError(f"数据库备份校验失败: {dst}")
    prune_backups(d, keep_recent=keep_recent, keep_weekly=keep_weekly)
    return dst


def verify_integrity(db_path: str) -> tuple[bool, str]:
    """对 SQLite 文件执行 ``PRAGMA integrity_check``，返回 ``(ok, detail)``。"""
    import os

    if not os.path.isfile(db_path) or os.path.getsize(db_path) == 0:
        return False, "文件不存在或为空"
    conn = sqlite3.connect(db_path)
    try:
        rows = conn.execute("PRAGMA integrity_check").fetchall()
        msgs = [str(r[0]) for r in rows]
        ok = len(msgs) == 1 and msgs[0].lower() == "ok"
        return ok, "; ".join(msgs)
    except sqlite3.DatabaseError as e:
        return False, str(e)
    finally:
        conn.close()


def restore_database(
    backup_path: str,
    target_db_path: str | None = None,
    *,
    backup_dir: str | None = None,
) -> dict[str, object]:
    """从备份恢复数据库：先校验备份、再备份当前库、再在线恢复并回读校验。"""
    import os

    src = os.path.abspath(backup_path)
    ok, detail = verify_integrity(src)
    if not ok:
        raise ValueError(f"备份文件完整性校验失败: {detail}")
    target = os.path.abspath(target_db_path or DB_PATH)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    pre_backup = snapshot_database(target, source="pre-restore", backup_dir=backup_dir)
    backup_database(src, target)
    ok_after, detail_after = verify_integrity(target)
    if not ok_after:
        raise OSError(f"恢复后目标库校验失败: {detail_after}")
    return {
        "restored_from": src,
        "target": target,
        "pre_restore_backup": pre_backup,
        "integrity": detail_after,
    }

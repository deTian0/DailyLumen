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
import re
import sqlite3
from datetime import datetime

from ..config import DB_PATH, SCHEMA_PATH
from ..core.tracks import normalize_legacy_item

# 当前 schema 版本（改动 schema.sql 结构时必须 +1 并新增对应迁移函数）
SCHEMA_VERSION = 12

# 数据表所有列（顺序即 upsert 列顺序）
COLUMNS = [
    "date", "weekday", "iso_week", "month", "training_day",
    "sleep_h", "sleep_quality", "bedtime",
    "wake_time", "nap_min", "deep_sleep_pct", "awake_count",
    "exercise_min", "exercise_src",
    "commute_done",
    "diet_kcal", "carbs_g", "fat_g", "protein_g",
    "meals_count", "breakfast_on_time", "phone_h",
    "deepwork_h", "learn_h", "life_h", "energy", "mood",
    "health_score", "work_score", "learn_score", "life_score",
    "system_score", "summary", "raw_path", "ingested_at",
]

# 这些列在任何情况下都跟着新值走（元数据 / 派生值，不是用户填报值）
# exercise_src 也在此列：它由 parse 每次重新判定（record / derived / None），
# 若走 COALESCE 就会出现「用户改成手填了、来源还写着 derived」的陈旧标记。
_ALWAYS_OVERWRITE = {"raw_path", "ingested_at", "iso_week", "month", "exercise_src"}


def _table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}


def _table_names(conn: sqlite3.Connection) -> set[str]:
    return {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'"
    )}


# ---------------------------------------------------------------------------
# 增量迁移
# ---------------------------------------------------------------------------

# 老库缺少的列: (列名, ALTER 语句)。只增不改，保证已有数据无损。
_ADD_COLUMNS = [
    ("carbs_g", "ALTER TABLE daily_reviews ADD COLUMN carbs_g INTEGER CHECK (carbs_g IS NULL OR carbs_g >= 0)"),
    ("fat_g", "ALTER TABLE daily_reviews ADD COLUMN fat_g INTEGER CHECK (fat_g IS NULL OR fat_g >= 0)"),
    ("protein_g", "ALTER TABLE daily_reviews ADD COLUMN protein_g INTEGER CHECK (protein_g IS NULL OR protein_g >= 0)"),
    ("exercise_src", "ALTER TABLE daily_reviews ADD COLUMN exercise_src TEXT"),
    # v11 -> v12：睡眠结构扩展。只记录 + 趋势，不参与四维评分。
    # ALTER 加不了 CHECK（SQLite 限制），新库走 schema.sql 带约束、老库升级无约束。
    ("wake_time", "ALTER TABLE daily_reviews ADD COLUMN wake_time INTEGER"),
    ("nap_min", "ALTER TABLE daily_reviews ADD COLUMN nap_min INTEGER"),
    ("deep_sleep_pct", "ALTER TABLE daily_reviews ADD COLUMN deep_sleep_pct INTEGER"),
    ("awake_count", "ALTER TABLE daily_reviews ADD COLUMN awake_count INTEGER"),
]

_TRACKS_DDL = """
CREATE TABLE personal_tracks (
    date      TEXT NOT NULL,
    track_key TEXT NOT NULL,
    category  TEXT NOT NULL,
    item_key  TEXT NOT NULL,
    item      TEXT NOT NULL,
    done      INTEGER CHECK (done IS NULL OR done IN (0, 1)),
    note      TEXT,
    PRIMARY KEY (date, track_key)
)
"""

# 索引统一在迁移完成后创建：老库的表在迁移前可能没有 item_key 列，
# 若把 CREATE INDEX 写进 schema.sql，升级途中会「引用尚不存在的列」而失败。
_INDEXES = [
    "CREATE INDEX IF NOT EXISTS idx_iso_week ON daily_reviews(iso_week)",
    "CREATE INDEX IF NOT EXISTS idx_month ON daily_reviews(month)",
    "CREATE INDEX IF NOT EXISTS idx_pt_item ON personal_tracks(item_key)",
    "CREATE INDEX IF NOT EXISTS idx_ti_item ON training_items(item_key)",
    "CREATE INDEX IF NOT EXISTS idx_hl_habit ON habit_logs(habit_key)",
    "CREATE INDEX IF NOT EXISTS idx_ll_topic ON learning_logs(topic_key)",
    "CREATE INDEX IF NOT EXISTS idx_rq_due ON review_queue(due_date)",
    "CREATE INDEX IF NOT EXISTS idx_ni_meal ON nutrition_items(date, meal)",
    "CREATE INDEX IF NOT EXISTS idx_pr_kind ON promises(kind, date)",
]

# 体征表（v5）：与 schema.sql 对齐；迁移路径在 schema 未跑时也能建表
_BODY_METRICS_DDL = """
CREATE TABLE IF NOT EXISTS body_metrics (
    date         TEXT PRIMARY KEY,
    weight_kg    REAL
        CHECK (weight_kg IS NULL OR (weight_kg > 0 AND weight_kg < 400)),
    body_fat_pct REAL
        CHECK (body_fat_pct IS NULL OR (body_fat_pct BETWEEN 0 AND 70)),
    waist_cm     REAL
        CHECK (waist_cm IS NULL OR (waist_cm > 0 AND waist_cm < 300)),
    src          TEXT
        CHECK (src IS NULL OR src IN ('scale', 'manual')),
    note         TEXT
)
"""

BODY_COLUMNS = [
    "date", "weight_kg", "body_fat_pct", "waist_cm", "src", "note",
]
# src 跟着新值走（与 exercise_src 同理）；用户填报的数值走 COALESCE
_BODY_ALWAYS_OVERWRITE = {"src"}

# 训练课 / 明细（v6）
_TRAINING_SESSIONS_DDL = """
CREATE TABLE IF NOT EXISTS training_sessions (
    date        TEXT NOT NULL,
    session_key TEXT NOT NULL,
    plan_name   TEXT,
    src         TEXT
        CHECK (src IS NULL OR src IN ('lianlian', 'self')),
    total_min   INTEGER
        CHECK (total_min IS NULL OR total_min >= 0),
    note        TEXT,
    PRIMARY KEY (date, session_key)
)
"""

_TRAINING_ITEMS_DDL = """
CREATE TABLE IF NOT EXISTS training_items (
    date        TEXT NOT NULL,
    session_key TEXT NOT NULL,
    item_key    TEXT NOT NULL,
    item        TEXT NOT NULL,
    sets        INTEGER,
    reps        INTEGER,
    minutes     REAL,
    load_kg     REAL,
    PRIMARY KEY (date, session_key, item_key)
)
"""

SESSION_COLUMNS = [
    "date", "session_key", "plan_name", "src", "total_min", "note",
]
ITEM_COLUMNS = [
    "date", "session_key", "item_key", "item", "sets", "reps", "minutes", "load_kg",
]

# 行为习惯（v7）
_HABIT_LOGS_DDL = """
CREATE TABLE IF NOT EXISTS habit_logs (
    date      TEXT NOT NULL,
    habit_key TEXT NOT NULL,
    category  TEXT NOT NULL,
    item      TEXT NOT NULL,
    done      INTEGER
        CHECK (done IS NULL OR done IN (0, 1)),
    src       TEXT,
    note      TEXT,
    PRIMARY KEY (date, habit_key)
)
"""

HABIT_COLUMNS = [
    "date", "habit_key", "category", "item", "done", "src", "note",
]

# 学习记录 + 复习队列（v8）
_LEARNING_LOGS_DDL = """
CREATE TABLE IF NOT EXISTS learning_logs (
    date      TEXT NOT NULL,
    topic_key TEXT NOT NULL,
    topic     TEXT NOT NULL,
    minutes   REAL
        CHECK (minutes IS NULL OR minutes >= 0),
    src       TEXT
        CHECK (src IS NULL OR src IN ('clickup', 'self', 'course')),
    artifact  TEXT,
    PRIMARY KEY (date, topic_key)
)
"""

_REVIEW_QUEUE_DDL = """
CREATE TABLE IF NOT EXISTS review_queue (
    topic_key TEXT PRIMARY KEY,
    topic     TEXT NOT NULL,
    stage     INTEGER NOT NULL DEFAULT 0,
    due_date  TEXT NOT NULL,
    last_seen TEXT,
    note      TEXT
)
"""

LEARNING_COLUMNS = [
    "date", "topic_key", "topic", "minutes", "src", "artifact",
]
QUEUE_COLUMNS = [
    "topic_key", "topic", "stage", "due_date", "last_seen", "note",
]

# 食物明细（v9 / M25）：独立指标区，不参与四维评分（G5），kcal 为估算值
# 列名用 item 而非路线图里写的 desc —— `desc` 是 SQL 保留字，
# 且本库其它明细表（training_items / personal_tracks / habit_logs）已统一用 item。
# seq 是同日表内顺序，保证「从 md 100% 可重建」（无天然主键）。
_NUTRITION_ITEMS_DDL = """
CREATE TABLE IF NOT EXISTS nutrition_items (
    date      TEXT NOT NULL,
    seq       INTEGER NOT NULL
        CHECK (seq >= 0),
    meal      TEXT NOT NULL
        CHECK (meal IN ('breakfast', 'lunch', 'dinner', 'snack', 'other')),
    item      TEXT NOT NULL,
    kcal      REAL
        CHECK (kcal IS NULL OR (kcal >= 0 AND kcal <= 5000)),
    protein_g REAL
        CHECK (protein_g IS NULL OR (protein_g >= 0 AND protein_g <= 500)),
    carb_g    REAL
        CHECK (carb_g IS NULL OR (carb_g >= 0 AND carb_g <= 1000)),
    fat_g     REAL
        CHECK (fat_g IS NULL OR (fat_g >= 0 AND fat_g <= 500)),
    note      TEXT,
    PRIMARY KEY (date, seq)
)
"""

NUTRITION_COLUMNS = [
    "date", "seq", "meal", "item", "kcal", "protein_g", "carb_g", "fat_g", "note",
]

# 承诺（v10 / M29）：改进点 + 明日 Top 3，独立指标区，**不参与四维评分**
# 权威：md「## 三、一个改进点」「## 四、明日 Top 3」→ ingest；可从 md 100% 重建
# - date 记**写下承诺那天**，对账对象是次日（due 由 date 推导，不落库）
# - kind ∈ {improvement, plan}；seq 是同日同类内顺序（无天然主键）
# - bucket 是分类桶（learn/exercise/...），由 core.promises.classify 派生，
#   随「先删后插」同步，因此仍满足「可从 md 重建」
_PROMISES_DDL = """
CREATE TABLE IF NOT EXISTS promises (
    date   TEXT NOT NULL,
    kind   TEXT NOT NULL
        CHECK (kind IN ('improvement', 'plan')),
    seq    INTEGER NOT NULL
        CHECK (seq >= 0),
    text   TEXT NOT NULL,
    bucket TEXT,
    PRIMARY KEY (date, kind, seq)
)
"""

PROMISES_COLUMNS = ["date", "kind", "seq", "text", "bucket"]

# --- v11：ClickUp 已完成任务快照（D2 / v1.37.0） ---------------------------
#
# 为什么快照而不是实时查：
#   1. 报告必须离线可用（`promises` / 周报 / doctor 都不该依赖网络）；
#   2. ClickUp 的 60s 超时 + 分页会让一次周报卡住十几秒；
#   3. **可复现**：同一天的判定不能因为「今天 ClickUp 又改了」而变。
#
# date 是**归属日**（`clickup.completion_day`：date_closed 那天，命中回拨取 due_date），
# 与 promises 的「次日」口径对齐。
# 权威方向：ClickUp → 本表（只读）。**绝不由本表反推复盘**。
_CLICKUP_DONE_DDL = """
CREATE TABLE IF NOT EXISTS clickup_done (
    date    TEXT NOT NULL,
    task_id TEXT NOT NULL,
    list_id TEXT NOT NULL,
    name    TEXT NOT NULL,
    owner   TEXT,
    minutes REAL,
    subject TEXT,
    is_self INTEGER
        CHECK (is_self IN (0, 1)),
    status  TEXT,
    PRIMARY KEY (date, task_id)
)
"""

CLICKUP_DONE_COLUMNS = [
    "date", "task_id", "list_id", "name", "owner", "minutes", "subject",
    "is_self", "status",
]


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
    body_created = "body_metrics" not in before_tables
    training_created = "training_sessions" not in before_tables
    habits_created = "habit_logs" not in before_tables
    learning_created = "learning_logs" not in before_tables
    nutrition_created = "nutrition_items" not in before_tables
    promises_created = "promises" not in before_tables
    clickup_done_created = "clickup_done" not in before_tables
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
    }


# ---------------------------------------------------------------------------
# 连接 / 建表
# ---------------------------------------------------------------------------

def get_conn(db_path: str | None = None) -> sqlite3.Connection:
    """打开数据库连接（row_factory=sqlite3.Row，启用 WAL + busy_timeout）。

    :param db_path: 指定数据库文件；省略则用 config.DB_PATH。
    """
    target = db_path or DB_PATH
    conn = sqlite3.connect(target)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 5000")
    conn.execute("PRAGMA foreign_keys = ON")
    if target != ":memory:":
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
    return conn


@contextlib.contextmanager
def open_db(db_path: str | None = None, *, init: bool = False):
    """统一 SQLite 上下文管理器：确保 WAL/busy_timeout/foreign_keys 与退出关闭。"""
    conn = init_db(db_path) if init else get_conn(db_path)
    try:
        yield conn
    finally:
        conn.close()


@contextlib.contextmanager
def open_readonly_db(db_path: str | None = None):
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
            "(date, seq, meal, item, kcal, protein_g, carb_g, fat_g, note) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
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


def fetch_by_date(conn: sqlite3.Connection, date_str: str):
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

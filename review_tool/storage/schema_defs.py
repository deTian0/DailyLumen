"""SQLite 表结构常量、列清单与索引定义（从 storage/db.py 拆出，T13）。"""
from __future__ import annotations

import sqlite3

# 当前 schema 版本（改动 schema.sql 结构时必须 +1 并新增对应迁移函数）
SCHEMA_VERSION = 21

# 数据表所有列（顺序即 upsert 列顺序）
COLUMNS = [
    "date", "weekday", "iso_week", "month", "training_day",
    "sleep_h", "sleep_quality", "bedtime",
    "wake_time", "nap_min", "deep_sleep_pct",
    "light_sleep_pct", "rem_sleep_pct", "awake_count",
    "sleep_efficiency_pct", "bedtime_dev_min",
    "sleep_hr_avg", "sleep_spo2_avg", "sleep_resp_avg", "sleep_hrv_avg",
    "exercise_min", "exercise_src",
    "commute_done",
    "diet_kcal", "carbs_g", "fat_g", "protein_g",
    "meals_count", "breakfast_on_time", "phone_h",
    "steps", "active_kcal", "active_min",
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
    # v15 -> v16：步数（客观采集；不参与四维评分）
    ("steps", "ALTER TABLE daily_reviews ADD COLUMN steps INTEGER"),
    # v17 -> v18：睡眠效率 / 入睡偏差（只记录 + 趋势，不参与四维评分）
    # ALTER 加不了 CHECK（SQLite 限制），新库走 schema.sql 带约束、老库升级无约束。
    ("sleep_efficiency_pct", "ALTER TABLE daily_reviews ADD COLUMN sleep_efficiency_pct INTEGER"),
    ("bedtime_dev_min", "ALTER TABLE daily_reviews ADD COLUMN bedtime_dev_min INTEGER"),
    # v20 -> v21：睡眠分期、睡眠健康体征（心率/血氧/呼吸率/HRV）、日常活力（消耗/时长）
    ("light_sleep_pct", "ALTER TABLE daily_reviews ADD COLUMN light_sleep_pct INTEGER"),
    ("rem_sleep_pct", "ALTER TABLE daily_reviews ADD COLUMN rem_sleep_pct INTEGER"),
    ("sleep_hr_avg", "ALTER TABLE daily_reviews ADD COLUMN sleep_hr_avg REAL"),
    ("sleep_spo2_avg", "ALTER TABLE daily_reviews ADD COLUMN sleep_spo2_avg REAL"),
    ("sleep_resp_avg", "ALTER TABLE daily_reviews ADD COLUMN sleep_resp_avg REAL"),
    ("sleep_hrv_avg", "ALTER TABLE daily_reviews ADD COLUMN sleep_hrv_avg REAL"),
    ("active_kcal", "ALTER TABLE daily_reviews ADD COLUMN active_kcal INTEGER"),
    ("active_min", "ALTER TABLE daily_reviews ADD COLUMN active_min INTEGER"),
]

# nutrition_items 增量补列（v20 -> v21）
_ADD_NUTRITION_COLUMNS = [
    ("amount_text", "ALTER TABLE nutrition_items ADD COLUMN amount_text TEXT"),
    ("eaten_at", "ALTER TABLE nutrition_items ADD COLUMN eaten_at TEXT"),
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
    "CREATE INDEX IF NOT EXISTS idx_ds_date_field ON data_sources(date, field)",
    "CREATE INDEX IF NOT EXISTS idx_ds_raw_hash ON data_sources(raw_hash)",
    "CREATE INDEX IF NOT EXISTS idx_au_date ON app_usage(date)",
    "CREATE INDEX IF NOT EXISTS idx_lc_due ON learning_cards(due_date)",
    "CREATE INDEX IF NOT EXISTS idx_lc_path ON learning_cards(path_key)",
    "CREATE INDEX IF NOT EXISTS idx_cr_card ON card_reviews(card_key)",
    "CREATE INDEX IF NOT EXISTS ix_fin_txn_month ON fin_transactions(month, txn_type)",
    "CREATE INDEX IF NOT EXISTS ix_fin_txn_date ON fin_transactions(date)",
    "CREATE INDEX IF NOT EXISTS ix_fin_txn_cat ON fin_transactions(month, cat1, cat2)",
    "CREATE INDEX IF NOT EXISTS idx_sh_date ON screen_hourly(date)",
    "CREATE INDEX IF NOT EXISTS idx_cr_date ON cardio_rides(date)",
    "CREATE INDEX IF NOT EXISTS idx_cr_hash ON cardio_rides(raw_hash)",
    "CREATE INDEX IF NOT EXISTS idx_ir_date ON inbody_reports(date)",
    "CREATE INDEX IF NOT EXISTS idx_ma_biz_date ON media_assets(biz_date)",
    "CREATE INDEX IF NOT EXISTS idx_ma_cat_ver ON media_assets(category, extracted_ver)",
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
    amount_text TEXT,
    eaten_at  TEXT,
    note      TEXT,
    PRIMARY KEY (date, seq)
)
"""

NUTRITION_COLUMNS = [
    "date", "seq", "meal", "item", "kcal", "protein_g", "carb_g", "fat_g",
    "amount_text", "eaten_at", "note",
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

# --- v13：客观字段来源标记（第二轮 I2.6 / P1.1） ---------------------------
#
# 每个客观字段的来源、置信度、是否估算/partial；与 md 数据块并行，
# 供 doctor 完整性视图与冲突合并使用。
_DATA_SOURCES_DDL = """
CREATE TABLE IF NOT EXISTS data_sources (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    date         TEXT NOT NULL,
    field        TEXT NOT NULL,
    source_kind  TEXT NOT NULL
        CHECK (source_kind IN ('screenshot', 'export_file', 'manual')),
    source_name  TEXT NOT NULL,
    confidence   REAL
        CHECK (confidence IS NULL OR (confidence >= 0 AND confidence <= 1)),
    is_estimated INTEGER NOT NULL DEFAULT 0
        CHECK (is_estimated IN (0, 1)),
    is_partial   INTEGER NOT NULL DEFAULT 0
        CHECK (is_partial IN (0, 1)),
    raw_hash     TEXT,
    imported_at  TEXT NOT NULL,
    meta_json    TEXT
)
"""

DATA_SOURCES_COLUMNS = [
    "id", "date", "field", "source_kind", "source_name", "confidence",
    "is_estimated", "is_partial", "raw_hash", "imported_at", "meta_json",
]

# --- v14：导入文件去重日志（第二轮 I2.4 / P1.1） ---------------------------
_IMPORT_LOG_DDL = """
CREATE TABLE IF NOT EXISTS import_log (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    file_hash    TEXT NOT NULL UNIQUE,
    file_name    TEXT NOT NULL,
    importer     TEXT NOT NULL,
    status       TEXT NOT NULL
        CHECK (status IN ('ok', 'failed', 'skipped')),
    record_count INTEGER
        CHECK (record_count IS NULL OR record_count >= 0),
    imported_at  TEXT NOT NULL,
    error        TEXT
)
"""

IMPORT_LOG_COLUMNS = [
    "id", "file_hash", "file_name", "importer", "status",
    "record_count", "imported_at", "error",
]

# --- v15：按应用屏幕使用明细（第二轮 I3.1 / P1.1） -----------------------
_APP_USAGE_DDL = """
CREATE TABLE IF NOT EXISTS app_usage (
    date         TEXT NOT NULL,
    app_name     TEXT NOT NULL,
    minutes      REAL NOT NULL
        CHECK (minutes >= 0 AND minutes <= 1440),
    category     TEXT,
    source_kind  TEXT NOT NULL
        CHECK (source_kind IN ('screenshot', 'export_file', 'manual')),
    is_partial   INTEGER NOT NULL DEFAULT 0
        CHECK (is_partial IN (0, 1)),
    PRIMARY KEY (date, app_name, source_kind)
)
"""

APP_USAGE_COLUMNS = [
    "date", "app_name", "minutes", "category", "source_kind", "is_partial",
]

# --- v17：下周实验（H1；DB 权威，不复用 promises） -----------------------
_EXPERIMENTS_DDL = """
CREATE TABLE IF NOT EXISTS experiments (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    title         TEXT NOT NULL,
    metric        TEXT NOT NULL,
    target        REAL,
    direction     TEXT NOT NULL
        CHECK (direction IN ('up', 'down', 'reach')),
    start_date    TEXT NOT NULL,
    end_date      TEXT NOT NULL,
    status        TEXT NOT NULL
        CHECK (status IN ('proposed', 'active', 'done', 'cancelled')),
    result_json   TEXT,
    created_at    TEXT NOT NULL,
    confirmed_at  TEXT
)
"""

EXPERIMENTS_COLUMNS = [
    "id", "title", "metric", "target", "direction",
    "start_date", "end_date", "status", "result_json",
    "created_at", "confirmed_at",
]

# --- v19：卡片级间隔重复（LP-N2）---------------------------------------------
# 正文权威在路径 ``笔记/*.md`` 的 ``## 卡片``；本表只存复习状态。
# 删卡 → archived=1，不丢 card_reviews 历史。
_LEARNING_CARDS_DDL = """
CREATE TABLE IF NOT EXISTS learning_cards (
    card_key      TEXT PRIMARY KEY,
    path_key      TEXT NOT NULL,
    unit_id       TEXT NOT NULL,
    question      TEXT NOT NULL,
    answer        TEXT NOT NULL,
    source_file   TEXT NOT NULL,
    stage         INTEGER NOT NULL DEFAULT 0
        CHECK (stage >= 0),
    due_date      TEXT NOT NULL,
    last_reviewed TEXT,
    streak        INTEGER NOT NULL DEFAULT 0
        CHECK (streak >= 0),
    lapses        INTEGER NOT NULL DEFAULT 0
        CHECK (lapses >= 0),
    archived      INTEGER NOT NULL DEFAULT 0
        CHECK (archived IN (0, 1)),
    updated_at    TEXT NOT NULL
)
"""

_CARD_REVIEWS_DDL = """
CREATE TABLE IF NOT EXISTS card_reviews (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    card_key     TEXT NOT NULL,
    reviewed_at  TEXT NOT NULL,
    rating       TEXT NOT NULL
        CHECK (rating IN ('会', '模糊', '不会')),
    prev_stage   INTEGER NOT NULL,
    next_stage   INTEGER NOT NULL
)
"""

LEARNING_CARDS_COLUMNS = [
    "card_key", "path_key", "unit_id", "question", "answer", "source_file",
    "stage", "due_date", "last_reviewed", "streak", "lapses", "archived",
    "updated_at",
]
CARD_REVIEWS_COLUMNS = [
    "id", "card_key", "reviewed_at", "rating", "prev_stage", "next_stage",
]

# --- v20：个人财务模块（fin_transactions / overrides / snapshots / budgets）---
_FIN_TRANSACTIONS_DDL = """
CREATE TABLE IF NOT EXISTS fin_transactions (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    txn_hash         TEXT UNIQUE NOT NULL,
    source           TEXT NOT NULL DEFAULT 'suishouji',
    txn_type         TEXT NOT NULL CHECK (txn_type IN (
                         'expense', 'income', 'refund', 'transfer', 'balance_adj', 'debt_adj'
                     )),
    occurred_at      TEXT NOT NULL,
    date             TEXT NOT NULL,
    month            TEXT NOT NULL,
    hour             INTEGER,
    cat1             TEXT NOT NULL DEFAULT '',
    cat2             TEXT NOT NULL DEFAULT '',
    account          TEXT NOT NULL DEFAULT '',
    account_to       TEXT NOT NULL DEFAULT '',
    currency         TEXT NOT NULL DEFAULT 'CNY',
    amount           REAL NOT NULL,
    merchant         TEXT NOT NULL DEFAULT '',
    project          TEXT NOT NULL DEFAULT '',
    recorder         TEXT NOT NULL DEFAULT '',
    note             TEXT NOT NULL DEFAULT '',
    counts_in_spend  INTEGER NOT NULL DEFAULT 1,
    counts_in_income INTEGER NOT NULL DEFAULT 0,
    import_id        INTEGER,
    created_at       TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
)
"""

_FIN_TXN_OVERRIDES_DDL = """
CREATE TABLE IF NOT EXISTS fin_txn_overrides (
    txn_hash   TEXT PRIMARY KEY,
    cat1       TEXT,
    cat2       TEXT,
    tag        TEXT NOT NULL DEFAULT '',
    note_extra TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
)
"""

_FIN_BALANCE_SNAPSHOTS_DDL = """
CREATE TABLE IF NOT EXISTS fin_balance_snapshots (
    month      TEXT NOT NULL,
    account    TEXT NOT NULL,
    kind       TEXT NOT NULL CHECK (kind IN ('asset', 'debt')),
    currency   TEXT NOT NULL DEFAULT 'CNY',
    balance    REAL NOT NULL,
    cny_amount REAL NOT NULL,
    note       TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    PRIMARY KEY (month, account)
)
"""

_FIN_BUDGETS_DDL = """
CREATE TABLE IF NOT EXISTS fin_budgets (
    month      TEXT NOT NULL,
    cat1       TEXT NOT NULL,
    amount     REAL NOT NULL CHECK (amount >= 0),
    updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    PRIMARY KEY (month, cat1)
)
"""

FIN_TXN_COLUMNS = [
    "txn_hash", "source", "txn_type", "occurred_at", "date", "month", "hour",
    "cat1", "cat2", "account", "account_to", "currency", "amount",
    "merchant", "project", "recorder", "note",
    "counts_in_spend", "counts_in_income", "import_id",
]

# --- v21：照片资产台账 & 细粒度明细（screen_hourly / cardio_rides / inbody_reports / media_assets）---
_SCREEN_HOURLY_DDL = """
CREATE TABLE IF NOT EXISTS screen_hourly (
    date        TEXT NOT NULL,
    hour        INTEGER NOT NULL
        CHECK (hour BETWEEN 0 AND 23),
    minutes     REAL NOT NULL
        CHECK (minutes >= 0 AND minutes <= 60),
    source_kind TEXT NOT NULL DEFAULT 'screenshot'
        CHECK (source_kind IN ('screenshot', 'export_file', 'manual')),
    PRIMARY KEY (date, hour, source_kind)
)
"""

_CARDIO_RIDES_DDL = """
CREATE TABLE IF NOT EXISTS cardio_rides (
    ride_key     TEXT PRIMARY KEY,
    date         TEXT NOT NULL,
    started_at   TEXT,
    duration_sec INTEGER
        CHECK (duration_sec IS NULL OR duration_sec >= 0),
    distance_km  REAL
        CHECK (distance_km IS NULL OR distance_km >= 0),
    kcal         REAL
        CHECK (kcal IS NULL OR kcal >= 0),
    carbon_g     REAL
        CHECK (carbon_g IS NULL OR carbon_g >= 0),
    saved_yuan   REAL
        CHECK (saved_yuan IS NULL OR saved_yuan >= 0),
    platform     TEXT NOT NULL DEFAULT 'meituan',
    route_hint   TEXT,
    raw_hash     TEXT,
    note         TEXT
)
"""

_INBODY_REPORTS_DDL = """
CREATE TABLE IF NOT EXISTS inbody_reports (
    measured_at                 TEXT PRIMARY KEY,
    date                        TEXT NOT NULL,
    device                      TEXT,
    inbody_score                INTEGER
        CHECK (inbody_score IS NULL OR (inbody_score BETWEEN 0 AND 120)),
    weight_kg                   REAL
        CHECK (weight_kg IS NULL OR (weight_kg > 0 AND weight_kg < 400)),
    skeletal_muscle_kg          REAL
        CHECK (skeletal_muscle_kg IS NULL OR skeletal_muscle_kg >= 0),
    body_fat_mass_kg            REAL
        CHECK (body_fat_mass_kg IS NULL OR body_fat_mass_kg >= 0),
    muscle_mass_kg              REAL
        CHECK (muscle_mass_kg IS NULL OR muscle_mass_kg >= 0),
    lean_body_mass_kg           REAL
        CHECK (lean_body_mass_kg IS NULL OR lean_body_mass_kg >= 0),
    body_fat_pct                REAL
        CHECK (body_fat_pct IS NULL OR (body_fat_pct BETWEEN 0 AND 70)),
    bmi                         REAL
        CHECK (bmi IS NULL OR (bmi > 0 AND bmi < 100)),
    total_body_water_l          REAL,
    intracellular_water_l       REAL,
    extracellular_water_l       REAL,
    ecw_ratio                   REAL,
    protein_kg                  REAL,
    mineral_kg                  REAL,
    bone_mineral_kg             REAL,
    body_cell_mass_kg           REAL,
    bmr_kcal                    INTEGER,
    visceral_fat_level          INTEGER,
    waist_hip_ratio             REAL,
    obesity_degree_pct          REAL,
    arm_circumference_cm        REAL,
    arm_muscle_circumference_cm REAL,
    smi                         REAL,
    recommended_kcal            INTEGER,
    target_weight_kg            REAL,
    weight_control_kg           REAL,
    fat_control_kg              REAL,
    muscle_control_kg           REAL,
    segments_json               TEXT,
    impedance_json              TEXT,
    assessment_json             TEXT,
    images_json                 TEXT,
    raw_json                    TEXT
)
"""

_MEDIA_ASSETS_DDL = """
CREATE TABLE IF NOT EXISTS media_assets (
    md5           TEXT PRIMARY KEY,
    archive_date  TEXT,
    biz_date      TEXT,
    category      TEXT NOT NULL DEFAULT 'unknown',
    source        TEXT,
    captured_at   TEXT,
    orig_path     TEXT,
    archive_path  TEXT NOT NULL,
    size_kb       REAL
        CHECK (size_kb IS NULL OR size_kb >= 0),
    extracted_ver INTEGER NOT NULL DEFAULT 0
        CHECK (extracted_ver >= 0),
    extracted_at  TEXT,
    note          TEXT
)
"""

SCREEN_HOURLY_COLUMNS = ["date", "hour", "minutes", "source_kind"]
CARDIO_RIDES_COLUMNS = [
    "ride_key", "date", "started_at", "duration_sec", "distance_km",
    "kcal", "carbon_g", "saved_yuan", "platform", "route_hint", "raw_hash", "note",
]
INBODY_REPORTS_COLUMNS = [
    "measured_at", "date", "device", "inbody_score",
    "weight_kg", "skeletal_muscle_kg", "body_fat_mass_kg", "muscle_mass_kg",
    "lean_body_mass_kg", "body_fat_pct", "bmi",
    "total_body_water_l", "intracellular_water_l", "extracellular_water_l", "ecw_ratio",
    "protein_kg", "mineral_kg", "bone_mineral_kg", "body_cell_mass_kg",
    "bmr_kcal", "visceral_fat_level", "waist_hip_ratio", "obesity_degree_pct",
    "arm_circumference_cm", "arm_muscle_circumference_cm", "smi", "recommended_kcal",
    "target_weight_kg", "weight_control_kg", "fat_control_kg", "muscle_control_kg",
    "segments_json", "impedance_json", "assessment_json", "images_json", "raw_json",
]
MEDIA_ASSETS_COLUMNS = [
    "md5", "archive_date", "biz_date", "category", "source", "captured_at",
    "orig_path", "archive_path", "size_kb", "extracted_ver", "extracted_at", "note",
]

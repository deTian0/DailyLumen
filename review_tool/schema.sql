-- 每日复盘数据库 schema
-- 单一数据源：所有每日复盘的「通用」结构化字段都落在这张表
-- 约束说明：CHECK 用于拦截脏数据，四维 1-10、质量 0-100、布尔 0/1、数值非负

CREATE TABLE IF NOT EXISTS daily_reviews (
    -- 主键：日期 (YYYY-MM-DD)，每天唯一一条
    date            TEXT PRIMARY KEY,          -- 2026-08-05
    weekday         TEXT,                       -- 周二
    iso_week        INTEGER,                    -- ISO 周号 (周一起)
    month           INTEGER,                    -- 月份索引 202608 (便于跨月查询)
    training_day    INTEGER
        CHECK (training_day IN (0, 1)),        -- 1=训练日 0=否

    -- 健康子指标（通用，人人都有）
    sleep_h         REAL
        CHECK (sleep_h IS NULL OR sleep_h >= 0),
    sleep_quality   INTEGER
        CHECK (sleep_quality IS NULL OR (sleep_quality BETWEEN 0 AND 100)),
    bedtime         INTEGER,                    -- 入睡时间: 距 00:00 的分钟数 (00:39 -> 39)
    -- 睡眠结构扩展（v12）：只记录 + 趋势，不参与四维评分、不催填
    wake_time       INTEGER,                    -- 起床时间: 距 00:00 的分钟数 (07:15 -> 435)
    nap_min         INTEGER
        CHECK (nap_min IS NULL OR nap_min >= 0),             -- 午睡时长 (min)
    deep_sleep_pct  INTEGER
        CHECK (deep_sleep_pct IS NULL OR (deep_sleep_pct BETWEEN 0 AND 100)),  -- 深睡占比 (%)
    light_sleep_pct INTEGER
        CHECK (light_sleep_pct IS NULL OR (light_sleep_pct BETWEEN 0 AND 100)), -- 浅睡占比 (%)
    rem_sleep_pct   INTEGER
        CHECK (rem_sleep_pct IS NULL OR (rem_sleep_pct BETWEEN 0 AND 100)),     -- REM 占比 (%)
    awake_count     INTEGER
        CHECK (awake_count IS NULL OR awake_count >= 0),     -- 夜间清醒次数
    -- 睡眠效率 / 入睡偏差（v18）：只记录 + 趋势，不参与四维评分、不催填
    sleep_efficiency_pct INTEGER
        CHECK (sleep_efficiency_pct IS NULL OR (sleep_efficiency_pct BETWEEN 0 AND 100)),  -- 睡眠效率 (%)
    bedtime_dev_min INTEGER,                    -- 入睡偏差(min)：晚=正、早=负（晚15→+15）
    -- 睡眠健康体征（v21）：小米运动健康截图提取；客观生理恢复指标，不参与四维评分
    sleep_hr_avg    REAL
        CHECK (sleep_hr_avg IS NULL OR (sleep_hr_avg > 0 AND sleep_hr_avg < 250)),     -- 睡眠平均心率 (bpm)
    sleep_spo2_avg  REAL
        CHECK (sleep_spo2_avg IS NULL OR (sleep_spo2_avg BETWEEN 50 AND 100)),         -- 睡眠平均血氧 (%)
    sleep_resp_avg  REAL
        CHECK (sleep_resp_avg IS NULL OR (sleep_resp_avg > 0 AND sleep_resp_avg < 100)), -- 睡眠平均呼吸率 (次/分)
    sleep_hrv_avg   REAL
        CHECK (sleep_hrv_avg IS NULL OR (sleep_hrv_avg >= 0 AND sleep_hrv_avg < 500)), -- 睡眠平均 HRV (ms)
    exercise_min    INTEGER
        CHECK (exercise_min IS NULL OR exercise_min >= 0),
    exercise_src    TEXT                        -- 运动时长来源: 'record'=字段填报
        CHECK (exercise_src IS NULL OR exercise_src IN ('record', 'derived', 'zero')),
                                                -- 'derived'=由「三件事」描述折算
                                                -- 'zero'=训练日未记录按 0 计（v1.3.2 口径）
                                                -- (NULL=无运动信息)
    commute_done    INTEGER
        CHECK (commute_done IN (0, 1)),        -- 1=通勤完成 0=否
    diet_kcal       INTEGER
        CHECK (diet_kcal IS NULL OR diet_kcal >= 0),
    carbs_g         INTEGER
        CHECK (carbs_g IS NULL OR carbs_g >= 0),      -- 碳水摄入 (g)
    fat_g           INTEGER
        CHECK (fat_g IS NULL OR fat_g >= 0),          -- 脂肪摄入 (g)
    protein_g       INTEGER
        CHECK (protein_g IS NULL OR protein_g >= 0),  -- 蛋白质摄入 (g)
    meals_count     INTEGER
        CHECK (meals_count IS NULL OR (meals_count BETWEEN 0 AND 6)),
    breakfast_on_time INTEGER
        CHECK (breakfast_on_time IN (0, 1)),   -- 1=早餐按时 0=否
    phone_h         REAL
        CHECK (phone_h IS NULL OR phone_h >= 0),
    steps           INTEGER
        CHECK (steps IS NULL OR steps >= 0),       -- 日步数（v16；客观采集，不评分）
    active_kcal     INTEGER
        CHECK (active_kcal IS NULL OR active_kcal >= 0),  -- 日常活动消耗 kcal（v21；活力指标）
    active_min      INTEGER
        CHECK (active_min IS NULL OR active_min >= 0),    -- 日常活动时长 min（v21；活力指标）

    -- 工作 / 学习 / 生活
    deepwork_h      REAL
        CHECK (deepwork_h IS NULL OR deepwork_h >= 0),
    learn_h         REAL
        CHECK (learn_h IS NULL OR learn_h >= 0),
    life_h          REAL
        CHECK (life_h IS NULL OR life_h >= 0),
    energy          TEXT,                       -- 精力 (可选,文本)
    mood            TEXT,                       -- 心情 (可选,文本)

    -- 四维自评 1-10
    health_score    INTEGER
        CHECK (health_score IS NULL OR (health_score BETWEEN 1 AND 10)),
    work_score      INTEGER
        CHECK (work_score IS NULL OR (work_score BETWEEN 1 AND 10)),
    learn_score     INTEGER
        CHECK (learn_score IS NULL OR (learn_score BETWEEN 1 AND 10)),
    life_score      INTEGER
        CHECK (life_score IS NULL OR (life_score BETWEEN 1 AND 10)),

    -- 派生: 系统分 = 四维均值 (四维度齐全才计算)
    system_score    REAL
        CHECK (system_score IS NULL OR (system_score BETWEEN 1 AND 10)),

    -- 叙事文本 (可选, 存摘要)
    summary         TEXT,

    -- 元数据
    raw_path        TEXT,                       -- 来源 md 文件
    ingested_at     TEXT                        -- 入库时间戳
);

-- 索引由 db.py 在迁移完成后统一创建（见 _create_indexes）：
-- 老库的 personal_tracks 在迁移前没有 item_key 列，索引若写在建表脚本里
-- 会在升级过程中因「引用了尚不存在的列」而报错。

-- 个人定制化打卡（服药 / 护肤 / 自定义）：不计入通用评分，单独统计
-- 与通用表解耦：小伙伴可自定义自己的个人项，无需改表结构
--
-- 【为什么用 track_key 当主键，而不是原始文本 item】
-- 打卡项的手写文本天然不稳定（同一个 CoQ10 可能写成「CoQ10 ×1」
-- 「晨间-CoQ10 ×1 ＋ Exia 早3」等），若直接用文本做键，同一项会裂成
-- 多种形态，依从率无法聚合。因此主键使用 tracks 模块归一化后的规范 ID：
--   item_key  规范项 ID，不含时段（coq10 / exia_am / vitb / movefree / skincare）
--   track_key item_key，时段明确时追加 @<slot>（coq10@morning / movefree@evening）；
--             时段未知则为裸 item_key（movefree）
-- 归一化规则定义在 config.PERSONAL_ITEMS + tracks.py。
CREATE TABLE IF NOT EXISTS personal_tracks (
    date      TEXT NOT NULL,                   -- 关联日期
    track_key TEXT NOT NULL,                   -- 规范 ID（含时段后缀，见上）
    category  TEXT NOT NULL,                   -- 服药 / 护肤 / 自定义类别
    item_key  TEXT NOT NULL,                   -- 规范项 ID（不含时段，用于聚合）
    item      TEXT NOT NULL,                   -- 展示名（如 CoQ10 ×1）
    done      INTEGER
        CHECK (done IS NULL OR done IN (0, 1)),-- 1=完成 0=未完成
    note      TEXT,                            -- 备注
    PRIMARY KEY (date, track_key)
);

-- 体征（体重 / 体脂 / 腰围）：独立指标区，不参与四维评分
-- BMI 不入源、不进库 —— 由 config.PROFILE["height_cm"] + weight_kg 在渲染时算
-- 不设对 daily_reviews 的外键：允许「只称了体重、没写复盘」的日子独立存在
CREATE TABLE IF NOT EXISTS body_metrics (
    date         TEXT PRIMARY KEY,              -- 与 daily_reviews.date 同口径
    weight_kg    REAL
        CHECK (weight_kg IS NULL OR (weight_kg > 0 AND weight_kg < 400)),
    body_fat_pct REAL
        CHECK (body_fat_pct IS NULL OR (body_fat_pct BETWEEN 0 AND 70)),
    waist_cm     REAL
        CHECK (waist_cm IS NULL OR (waist_cm > 0 AND waist_cm < 300)),
    src          TEXT
        CHECK (src IS NULL OR src IN ('scale', 'manual')),  -- 体脂秤截图 / 手填
    note         TEXT
);

-- 训练课（session）+ 动作明细（items）：独立指标区，不直接改四维评分
-- exercise_min 仍是健康分唯一运动输入；明细合计仅在字段为空时派生（R2）
-- 不设对 daily_reviews 的外键：允许「只录了训练、没写复盘」的日子
CREATE TABLE IF NOT EXISTS training_sessions (
    date        TEXT NOT NULL,
    session_key TEXT NOT NULL,        -- 'main' / 'morning' / 'evening'
    plan_name   TEXT,                 -- 课表名（如 'A-胸背'）
    src         TEXT
        CHECK (src IS NULL OR src IN ('lianlian', 'self')),
    total_min   INTEGER
        CHECK (total_min IS NULL OR total_min >= 0),
    note        TEXT,
    PRIMARY KEY (date, session_key)
);

CREATE TABLE IF NOT EXISTS training_items (
    date        TEXT NOT NULL,
    session_key TEXT NOT NULL,
    item_key    TEXT NOT NULL,        -- 归一化动作 key（在 config.TRAINING_MOVES 里）
    item        TEXT NOT NULL,        -- 展示名
    sets        INTEGER,
    reps        INTEGER,
    minutes     REAL,
    load_kg     REAL,
    PRIMARY KEY (date, session_key, item_key)
);

-- 行为习惯（ClickUp「习惯与打卡」快照）：独立指标区，不参与四维评分
-- 与 personal_tracks（补剂/护肤）物理隔离，永不合并（R3）
-- 权威：ClickUp 执行层 → 本表快照（唯一 ClickUp→库写方向）；可从 ClickUp 快照重建
CREATE TABLE IF NOT EXISTS habit_logs (
    date      TEXT NOT NULL,
    habit_key TEXT NOT NULL,        -- 归一化 key（在 config.HABITS 里）
    category  TEXT NOT NULL,        -- 行为习惯（固定值，便于与 personal_tracks 区分）
    item      TEXT NOT NULL,        -- 展示名
    done      INTEGER
        CHECK (done IS NULL OR done IN (0, 1)),
    src       TEXT,                 -- 'clickup'
    note      TEXT,
    PRIMARY KEY (date, habit_key)
);

-- 学习记录（教师角色）：独立指标区，不参与四维评分（G5）
-- 权威：md「附录 · 学习记录」→ ingest；可从 md 100% 重建
CREATE TABLE IF NOT EXISTS learning_logs (
    date      TEXT NOT NULL,
    topic_key TEXT NOT NULL,        -- 归一化主题（config.LEARNING_TOPICS 或 slugify）
    topic     TEXT NOT NULL,        -- 展示名
    minutes   REAL
        CHECK (minutes IS NULL OR minutes >= 0),
    src       TEXT
        CHECK (src IS NULL OR src IN ('clickup', 'self', 'course')),
    artifact  TEXT,                 -- 产出物（笔记 / 代码 / 章节）
    PRIMARY KEY (date, topic_key)
);

-- 复习队列：派生表，必须可从 learning_logs 完全重建（stage 由历史学习次数推算）
-- note 在重建路径上恒为 NULL（不存无法重建的状态）
CREATE TABLE IF NOT EXISTS review_queue (
    topic_key TEXT PRIMARY KEY,
    topic     TEXT NOT NULL,
    stage     INTEGER NOT NULL DEFAULT 0,
    due_date  TEXT NOT NULL,
    last_seen TEXT,
    note      TEXT
);

-- 索引见文件开头说明，由 db.py 统一创建。

-- 食物明细（v9 / M25）：独立指标区，不参与四维评分（G5）
-- 权威：md「附录 · 食物明细」→ ingest；可从 md 100% 重建
-- 无天然主键，seq 是同日表内顺序；kcal 为估算值（不做精确化）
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
    amount_text TEXT,                              -- 份量/克重原文（v21，如 '180.0克'）
    eaten_at  TEXT,                                -- 进食/记录时间（v21，如 '21:29'）
    note      TEXT,
    PRIMARY KEY (date, seq)
);

-- 承诺（v10 / M29）：改进点 + 明日 Top 3，独立指标区，不参与四维评分
-- 权威：md「## 三、一个改进点」「## 四、明日 Top 3」→ ingest；可从 md 100% 重建
-- date 记写下承诺那天，对账对象是次日（due 由 date 推导，不落库）
-- bucket 是分类桶（learn / exercise / diet / sleep / phone / work / supplement），
-- 由 core.promises.classify 派生，随「先删后插」同步
CREATE TABLE IF NOT EXISTS promises (
    date   TEXT NOT NULL,
    kind   TEXT NOT NULL
        CHECK (kind IN ('improvement', 'plan')),
    seq    INTEGER NOT NULL
        CHECK (seq >= 0),
    text   TEXT NOT NULL,
    bucket TEXT,
    PRIMARY KEY (date, kind, seq)
);

-- ClickUp 已完成任务快照（v11 / D2）：承诺对账的「工作旁证」来源
-- 权威方向：ClickUp → 本表（只读）。绝不由本表反推复盘。
-- date = 归属日（clickup.completion_day：date_closed，命中「次日补勾」回拨取 due_date）
-- minutes 从任务名「姓名-Nh-描述」里的 Nh 解析；解析不出为 NULL（≠ 0）
-- is_self = 1 仅当 assignee 是本人 或 姓名前缀是本人 —— 同事工时不算自己的证据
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
);

-- 客观字段来源标记（v13 / I2.6）：每个客观字段的来源、置信度、是否估算/partial
-- 与 md 数据块并行；供 doctor 完整性视图与冲突合并使用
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
);

-- 导入文件去重日志（v14 / I2.4）：以文件哈希跳过重复导入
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
);

-- 按应用屏幕使用明细（v15 / I3.1）：列表和 ≤ 总时长；partial 不覆盖完整数据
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
);

-- 行为实验（v17 / H1）：DB 权威；用户确认后才 active，不自动生效；不复用 promises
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
);

-- 卡片级间隔重复（v19 / LP-N2）：复习状态归 DB；正文权威在笔记 md ## 卡片
-- 删卡归档（archived=1），不丢 card_reviews 历史。索引由 db.py 统一创建。
CREATE TABLE IF NOT EXISTS learning_cards (
    card_key      TEXT PRIMARY KEY,          -- path_key:unit_id:hash8
    path_key      TEXT NOT NULL,
    unit_id       TEXT NOT NULL,
    question      TEXT NOT NULL,
    answer        TEXT NOT NULL,
    source_file   TEXT NOT NULL,             -- 相对路径或文件名
    stage         INTEGER NOT NULL DEFAULT 0
        CHECK (stage >= 0),
    due_date      TEXT NOT NULL,             -- YYYY-MM-DD
    last_reviewed TEXT,
    streak        INTEGER NOT NULL DEFAULT 0
        CHECK (streak >= 0),
    lapses        INTEGER NOT NULL DEFAULT 0
        CHECK (lapses >= 0),
    archived      INTEGER NOT NULL DEFAULT 0
        CHECK (archived IN (0, 1)),
    updated_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS card_reviews (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    card_key     TEXT NOT NULL,
    reviewed_at  TEXT NOT NULL,
    rating       TEXT NOT NULL
        CHECK (rating IN ('会', '模糊', '不会')),
    prev_stage   INTEGER NOT NULL,
    next_stage   INTEGER NOT NULL
);

-- 个人财务模块（v20）：流水主表、人工覆盖标注、月末余额快照、分类预算
-- 索引由 db.py 统一创建。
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
);

CREATE TABLE IF NOT EXISTS fin_txn_overrides (
    txn_hash   TEXT PRIMARY KEY,
    cat1       TEXT,
    cat2       TEXT,
    tag        TEXT NOT NULL DEFAULT '',
    note_extra TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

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
);

CREATE TABLE IF NOT EXISTS fin_budgets (
    month      TEXT NOT NULL,
    cat1       TEXT NOT NULL,
    amount     REAL NOT NULL CHECK (amount >= 0),
    updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    PRIMARY KEY (month, cat1)
);

-- ===========================================================================
-- 照片信息资产与细粒度生理/有氧/体成分明细（v21）
-- 全部为客观采集数据，不参与四维评分；图片原文件留在磁盘，库里只存路径与 MD5。
-- ===========================================================================

-- 小时级屏幕使用分布（v21）：还原系统屏幕统计 24 小时柱状图
CREATE TABLE IF NOT EXISTS screen_hourly (
    date        TEXT NOT NULL,
    hour        INTEGER NOT NULL
        CHECK (hour BETWEEN 0 AND 23),
    minutes     REAL NOT NULL
        CHECK (minutes >= 0 AND minutes <= 60),
    source_kind TEXT NOT NULL DEFAULT 'screenshot'
        CHECK (source_kind IN ('screenshot', 'export_file', 'manual')),
    PRIMARY KEY (date, hour, source_kind)
);

-- 骑行 / 通勤有氧订单明细（v21）：美团单车等单次有氧记录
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
);

-- InBody 专业体成分报告（v21）：完整保留标量 + 五节段均衡 + 多频生物电阻抗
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
);

-- 照片资产台账（v21）：索引历史归档照片，按 extracted_ver 支持未来扩字段增量回溯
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
);

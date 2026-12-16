"""领域静态目录与业务规则（从 ``review_tool/config.py`` 拆分）。

所有对外符号均在 ``review_tool/config.py`` 原路径兼容重导出。
"""
from __future__ import annotations

from typing import TypedDict


class NutritionRulesConfig(TypedDict):
    extreme_kcal: int
    extreme_streak_days: int
    max_suggest_foods: int
    expected_meals: int
    snack_soft_max: int
    evening_kcal_share_soft: float
    evening_includes_snack: bool
    structure_weights: dict[str, float]


class _HabitSpecRequired(TypedDict):
    key: str
    label: str
    aliases: list[str]
    target_per_week: int
    alert_days: int


class HabitSpec(_HabitSpecRequired, total=False):
    enabled: bool


class PromiseBucketSpec(TypedDict):
    key: str
    label: str
    field: str
    keywords: list[str]


class BodyweightMoveSpec(TypedDict):
    aliases: list[str]
    per_minute: float
    set_rest_sec: float
    default_reps: int


class _TrainingMoveRequired(TypedDict):
    aliases: list[str]
    body_part: str


class TrainingMoveSpec(_TrainingMoveRequired, total=False):
    per_minute: float
    set_rest_sec: float
    default_reps: int
    default_set_min: float


# ---------------------------------------------------------------------------
# 常吃食物库（M12 · 建议侧静态配置，不做记录表）
# ---------------------------------------------------------------------------

FOOD_LIB = [
    # —— 蛋白主源 ——
    {
        "key": "chicken_breast", "name": "鸡胸肉", "unit": "g", "per": 100,
        "kcal": 133, "carbs": 0, "protein": 23.1, "fat": 5,
        "aliases": ["鸡胸", "鸡胸肉"],
    },
    {
        "key": "egg", "name": "鸡蛋", "unit": "个", "per": 1,
        "kcal": 72, "carbs": 0.4, "protein": 6.3, "fat": 5,
        "aliases": ["鸡蛋", "蛋"],
    },
    {
        "key": "milk", "name": "牛奶", "unit": "ml", "per": 100,
        "kcal": 54, "carbs": 5, "protein": 3.2, "fat": 3.2,
        "aliases": ["牛奶", "全脂牛奶"],
    },
    {
        "key": "greek_yogurt", "name": "希腊酸奶", "unit": "g", "per": 100,
        "kcal": 97, "carbs": 3.6, "protein": 9, "fat": 5,
        "aliases": ["希腊酸奶", "酸奶"],
    },
    {
        "key": "tofu", "name": "北豆腐", "unit": "g", "per": 100,
        "kcal": 76, "carbs": 1.9, "protein": 8.1, "fat": 4.8,
        "aliases": ["豆腐", "北豆腐"],
    },
    {
        "key": "shrimp", "name": "虾仁", "unit": "g", "per": 100,
        "kcal": 93, "carbs": 0.2, "protein": 18.6, "fat": 1.4,
        "aliases": ["虾仁", "虾"],
    },
    {
        "key": "lean_beef", "name": "瘦牛肉", "unit": "g", "per": 100,
        "kcal": 125, "carbs": 0, "protein": 20.2, "fat": 4.4,
        "aliases": ["瘦牛肉", "牛肉"],
    },
    {
        "key": "salmon", "name": "三文鱼", "unit": "g", "per": 100,
        "kcal": 208, "carbs": 0, "protein": 20, "fat": 13,
        "aliases": ["三文鱼", "鲑鱼"],
    },
    {
        "key": "whey", "name": "乳清蛋白粉", "unit": "g", "per": 30,
        "kcal": 120, "carbs": 2, "protein": 24, "fat": 1.5,
        "aliases": ["蛋白粉", "乳清", "whey"],
    },
    {
        "key": "cottage_cheese", "name": "低脂奶酪", "unit": "g", "per": 100,
        "kcal": 98, "carbs": 3.4, "protein": 11, "fat": 4.3,
        "aliases": ["低脂奶酪", "cottage cheese"],
    },
    # —— 碳水主源 ——
    {
        "key": "rice", "name": "米饭", "unit": "g", "per": 100,
        "kcal": 116, "carbs": 26, "protein": 2.6, "fat": 0.3,
        "aliases": ["米饭", "白米饭", "米饭（熟）"],
    },
    {
        "key": "oats", "name": "燕麦片", "unit": "g", "per": 100,
        "kcal": 367, "carbs": 66, "protein": 13, "fat": 7,
        "aliases": ["燕麦", "燕麦片"],
    },
    {
        "key": "whole_bread", "name": "全麦面包", "unit": "g", "per": 100,
        "kcal": 247, "carbs": 41, "protein": 13, "fat": 4.2,
        "aliases": ["全麦面包", "全麦吐司"],
    },
    {
        "key": "sweet_potato", "name": "红薯", "unit": "g", "per": 100,
        "kcal": 99, "carbs": 24, "protein": 1.6, "fat": 0.2,
        "aliases": ["红薯", "地瓜"],
    },
    {
        "key": "potato", "name": "土豆", "unit": "g", "per": 100,
        "kcal": 77, "carbs": 17, "protein": 2, "fat": 0.1,
        "aliases": ["土豆", "马铃薯"],
    },
    {
        "key": "pasta", "name": "意面", "unit": "g", "per": 100,
        "kcal": 131, "carbs": 25, "protein": 5, "fat": 1.1,
        "aliases": ["意面", "意大利面", "意面（熟）"],
    },
    {
        "key": "banana", "name": "香蕉", "unit": "个", "per": 1,
        "kcal": 107, "carbs": 27, "protein": 1.3, "fat": 0.4,
        "aliases": ["香蕉"],
    },
    {
        "key": "apple", "name": "苹果", "unit": "个", "per": 1,
        "kcal": 104, "carbs": 28, "protein": 0.5, "fat": 0.3,
        "aliases": ["苹果"],
    },
    # —— 蔬果 / 脂肪 ——
    {
        "key": "broccoli", "name": "西兰花", "unit": "g", "per": 100,
        "kcal": 34, "carbs": 7, "protein": 2.8, "fat": 0.4,
        "aliases": ["西兰花", "花椰菜"],
    },
    {
        "key": "spinach", "name": "菠菜", "unit": "g", "per": 100,
        "kcal": 23, "carbs": 3.6, "protein": 2.9, "fat": 0.4,
        "aliases": ["菠菜"],
    },
    {
        "key": "cucumber", "name": "黄瓜", "unit": "g", "per": 100,
        "kcal": 15, "carbs": 3.6, "protein": 0.7, "fat": 0.1,
        "aliases": ["黄瓜"],
    },
    {
        "key": "avocado", "name": "牛油果", "unit": "g", "per": 100,
        "kcal": 160, "carbs": 8.5, "protein": 2, "fat": 15,
        "aliases": ["牛油果", "鳄梨"],
    },
    {
        "key": "peanut", "name": "花生", "unit": "g", "per": 100,
        "kcal": 567, "carbs": 16, "protein": 26, "fat": 49,
        "aliases": ["花生", "花生米"],
    },
    {
        "key": "walnut", "name": "核桃", "unit": "g", "per": 100,
        "kcal": 654, "carbs": 14, "protein": 15, "fat": 65,
        "aliases": ["核桃"],
    },
    {
        "key": "olive_oil", "name": "橄榄油", "unit": "g", "per": 10,
        "kcal": 90, "carbs": 0, "protein": 0, "fat": 10,
        "aliases": ["橄榄油"],
    },
    {
        "key": "soy_milk", "name": "原味豆浆", "unit": "ml", "per": 100,
        "kcal": 31, "carbs": 1.2, "protein": 3, "fat": 1.6,
        "aliases": ["豆浆", "原味豆浆"],
    },
]

# 营养报告规则（阈值是配置，不进表 —— G4）
# F1 / FR-E4：三餐结构分是**独立指标**，不进四维（G5）
NUTRITION_RULES: NutritionRulesConfig = {
    "extreme_kcal": 1000,
    "extreme_streak_days": 3,
    "max_suggest_foods": 3,
    "expected_meals": 3,
    "snack_soft_max": 2,
    "evening_kcal_share_soft": 0.40,
    "evening_includes_snack": False,
    "structure_weights": {
        "breakfast": 0.35,
        "snack": 0.30,
        "evening": 0.35,
    },
}

# ---------------------------------------------------------------------------
# 个人打卡项定义（单一来源；与 HABITS 物理隔离 —— R3）
# ---------------------------------------------------------------------------

PERSONAL_ITEMS = [
    {
        "category": "服药", "key": "coq10", "per_slot": False, "slot": "morning",
        "label": "CoQ10 ×1", "aliases": ["CoQ10", "辅酶Q10"],
    },
    {
        "category": "服药", "key": "exia_am", "per_slot": False, "slot": "morning",
        "label": "Exia 早3", "aliases": ["Exia 早3", "Exia早3", "Exia 早"],
    },
    {
        "category": "服药", "key": "vitb", "per_slot": False, "slot": "noon",
        "label": "复合维生素B族 ×1", "aliases": ["复合维生素B族", "维生素B族"],
    },
    {
        "category": "服药", "key": "exia_pm", "per_slot": False, "slot": "evening",
        "label": "Exia 晚3", "aliases": ["Exia 晚3", "Exia晚3", "Exia 晚"],
    },
    {
        "category": "服药", "key": "movefree", "per_slot": True, "slot": None,
        "label": "Move Free 红色 ×1", "aliases": ["Move Free", "MoveFree", "move free"],
    },
    {
        "category": "护肤", "key": "skincare", "per_slot": False, "slot": None,
        "label": "护肤", "aliases": ["护肤"],
    },
]

SUPPLEMENT_MARKER = "补剂"

# ---------------------------------------------------------------------------
# 行为习惯（ClickUp「习惯与打卡」list；与 PERSONAL_ITEMS 永不合并 —— R3）
# ---------------------------------------------------------------------------

HABITS: list[HabitSpec] = [
    {
        "key": "reading_30",
        "label": "每日阅读 30 分钟",
        "aliases": ["每日阅读 30 分钟", "每日阅读30分钟", "每日阅读"],
        "target_per_week": 7,
        "alert_days": 3,
    },
    {
        "key": "lianlian",
        "label": "练练健身",
        "aliases": ["练练健身", "练练"],
        "target_per_week": 5,
        "alert_days": 3,
    },
    {
        "key": "notes_app",
        "label": "整理随手记 app 数据",
        "aliases": ["整理随手记app数据", "整理随手记 app 数据", "整理随手记"],
        "target_per_week": 7,
        "alert_days": 5,
    },
    {
        "key": "daily_review",
        "label": "每日复盘总结",
        "aliases": ["每日复盘总结", "每日复盘"],
        "target_per_week": 7,
        "alert_days": 2,
    },
    {
        "key": "maimemo",
        "label": "墨墨背单词",
        "aliases": ["墨墨背单词app", "墨墨背单词 app", "墨墨背单词", "墨墨"],
        "target_per_week": 7,
        "alert_days": 3,
    },
    {
        "key": "good_habit",
        "label": "寻找并调整好习惯",
        "aliases": [
            "寻找一些个人提升的好习惯，然后调整自己",
            "寻找并调整好习惯",
            "寻找一些个人提升的好习惯",
        ],
        "target_per_week": 3,
        "alert_days": 7,
        "enabled": False,
    },
]

ACTIVE_HABITS: list[HabitSpec] = [h for h in HABITS if h.get("enabled", True)]

# ---------------------------------------------------------------------------
# 学习主题目录 + 间隔重复 + 周学习规则
# ---------------------------------------------------------------------------

LEARNING_TOPICS = [
    {"key": "python", "label": "Python", "aliases": ["Python", "python", "Py"]},
    {"key": "system_design", "label": "系统设计", "aliases": ["系统设计", "System Design", "架构"]},
    {"key": "english", "label": "英语", "aliases": ["英语", "English", "英文"]},
    {"key": "reading", "label": "阅读", "aliases": ["阅读", "读书", "Reading"]},
    {"key": "growth_course", "label": "成长课", "aliases": ["成长课", "14周计划", "成长课 · 14周计划"]},
]

SPACED_REPEAT = {"intervals": [1, 3, 7, 16]}

LEARNING_WEEK_RULES = {
    "booklist_enabled": True,
    "booklist_max": 10,
    "booklist_recent_closed_days": 14,
    "weread_enabled": True,
    "clickup_enabled": True,
    "paths_enabled": True,
}

# ---------------------------------------------------------------------------
# 承诺对账（v10 / M29）
# ---------------------------------------------------------------------------

PROMISE_BUCKETS: list[PromiseBucketSpec] = [
    {
        "key": "supplement", "label": "补剂", "field": "personal_tracks",
        "keywords": ["CoQ10", "coq10", "Move Free", "Exia", "维生素B", "维B", "补剂", "鱼油", "钙片"],
    },
    {
        "key": "exercise", "label": "运动", "field": "exercise_min",
        "keywords": ["练练", "健身", "训练", "跑步", "运动", "锻炼", "拉伸", "俯卧撑", "深蹲", "通勤骑行"],
    },
    {
        "key": "learn", "label": "学习", "field": "learn_h",
        "keywords": [
            "积极心理学", "微信读书", "背单词", "墨墨", "成长课", "听课",
            "看课", "读书", "阅读", "第0", "第1", "讲", "章节", "学习",
        ],
    },
    {
        "key": "diet", "label": "饮食", "field": "fat_g",
        "keywords": [
            "脂肪", "热量", "kcal", "大卡", "碳水", "蛋白质",
            "肥肠", "主菜", "外卖", "加餐", "饮食", "午餐", "晚餐", "早餐",
        ],
    },
    {
        "key": "sleep", "label": "睡眠", "field": "bedtime",
        "keywords": [
            "入睡", "睡觉", "早睡", "手机离手", "放下手机", "躺下",
            "手机放客厅", "关灯", "熄灯", "上床", "洗漱",
        ],
    },
    {
        "key": "phone", "label": "手机", "field": "phone_h",
        "keywords": ["手机", "屏幕", "刷视频", "短视频", "番茄小说", "王者荣耀", "玩游戏", "打游戏"],
    },
    {
        "key": "work", "label": "工作", "field": "deepwork_h",
        "keywords": ["深度工作", "禅道", "加班", "工时", "日报", "周报", "代码", "合并", "重构", "部署", "接口", "需求", "工作"],
    },
]

PROMISE_KINDS = {
    "improvement": {"label": "改进点", "heading": "改进点"},
    "plan": {"label": "明日 Top 3", "heading": "明日"},
}

PROMISE_PROMPT_LINES = [
    "通常落在：睡太晚 / 屏幕太久 / 一件一直拖着的事 / 某次情绪消耗。",
    "如果今天只改一件事让明天更好，改什么？写不出就空着。",
    "明天最想推进的三件事，写就行，不强求完成。",
    "只写一个，越具体越好（动作 + 时间）。",
    "给重要的事配一个时间锚点（如「19:30 提醒 Keep」），更容易落地。",
]

PROMISE_EMPTY_MARKERS = [
    "空", "（空）", "(空)", "无", "没有", "（未填写）", "(未填写)", "未填写",
    "忘记了", "忘了", "想不到", "不记得了", "记不得了", "想不出",
]

PROMISE_DECLINED_MARKERS = [
    "今天不设", "今日不设", "今天不设改进点", "本次不设", "不设", "跳过",
    "今天跳过", "今天没有改进点", "无改进点",
]
PROMISE_DECLINED_BUCKET = "declined"

# ---------------------------------------------------------------------------
# 徒手训练折算 + 训练动作目录 / 教练规则
# ---------------------------------------------------------------------------

BODYWEIGHT_MOVES: dict[str, BodyweightMoveSpec] = {
    "俯卧撑": {"aliases": ["俯卧撑", "掌上压", "push-up", "pushup", "push up"], "per_minute": 20, "set_rest_sec": 60, "default_reps": 20},
    "深蹲": {"aliases": ["深蹲", "徒手深蹲", "自重深蹲", "squat"], "per_minute": 15, "set_rest_sec": 60, "default_reps": 15},
    "卷腹": {"aliases": ["卷腹", "仰卧起坐", "crunch"], "per_minute": 25, "set_rest_sec": 45, "default_reps": 20},
    "平板支撑": {"aliases": ["平板支撑", "平板", "plank"], "per_minute": 1, "set_rest_sec": 30, "default_reps": 60},
    "波比跳": {"aliases": ["波比跳", "波比", "burpee", "burpees"], "per_minute": 10, "set_rest_sec": 60, "default_reps": 10},
}

BODYWEIGHT_RULES = {
    "min_session_min": 10,
    "max_session_min": 45,
    "max_reps": 1000,
}

TRAINING_MOVES: dict[str, TrainingMoveSpec] = {
    "俯卧撑": {"aliases": ["俯卧撑", "掌上压", "push-up", "pushup", "push up"], "body_part": "胸", "per_minute": 20, "set_rest_sec": 60, "default_reps": 20},
    "深蹲": {"aliases": ["深蹲", "徒手深蹲", "自重深蹲", "squat"], "body_part": "腿", "per_minute": 15, "set_rest_sec": 60, "default_reps": 15},
    "卷腹": {"aliases": ["卷腹", "仰卧起坐", "crunch"], "body_part": "核心", "per_minute": 25, "set_rest_sec": 45, "default_reps": 20},
    "平板支撑": {"aliases": ["平板支撑", "平板", "plank"], "body_part": "核心", "per_minute": 1, "set_rest_sec": 30, "default_reps": 60},
    "波比跳": {"aliases": ["波比跳", "波比", "burpee", "burpees"], "body_part": "全身", "per_minute": 10, "set_rest_sec": 60, "default_reps": 10},
    "卧推": {"aliases": ["卧推", "杠铃卧推", "哑铃卧推", "bench"], "body_part": "胸", "default_set_min": 2.5},
    "划船": {"aliases": ["划船", "杠铃划船", "哑铃划船", "row"], "body_part": "背", "default_set_min": 2.5},
    "硬拉": {"aliases": ["硬拉", "罗马尼亚硬拉", "deadlift"], "body_part": "腿", "default_set_min": 3.0},
    "肩推": {"aliases": ["肩推", "推举", "哑铃肩推", "overhead press"], "body_part": "肩", "default_set_min": 2.0},
    "跑步": {"aliases": ["跑步", "慢跑", "有氧跑", "run", "running"], "body_part": "有氧"},
    "引体向上": {"aliases": ["引体向上", "引体", "pull-up", "pullup"], "body_part": "背", "per_minute": 8, "set_rest_sec": 90, "default_reps": 5},
}

TRAINING_PLAN: dict[int, str] = {}

COACH_RULES = {
    "min_ratio": 0.8,
    "max_consecutive_days": 3,
    "progression_cv": 0.10,
    "add_sets": 1,
    "add_reps": 2,
    "body_part_gap_hours": 48,
    "progression_lookback": 3,
}

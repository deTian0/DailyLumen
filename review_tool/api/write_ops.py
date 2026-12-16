"""Web 看板写操作门面（W9 起；W13 按域拆到 ``api/writes/``，本模块只做稳定导出）。

两段式：``plan_*`` 只算预览（不写任何东西），把「将要写的确切内容」存进服务端一次性
确认 token；``confirm(token)`` 才执行，且执行的正是预览过的内容（不二次拉 ClickUp /
不二次调 DeepSeek）。约束见 ``writes/base.py``；各域：

- ``writes/habits``     habits sync → ``habit_logs``（不碰 ``personal_tracks``，R3）
- ``writes/review_md``  AI 草稿写入 / 定稿（只写 md）
- ``writes/clickup``    建任务 / 改状态 / 批量 / clickup-pull 快照 / clickup-habit 代勾（B15）
- ``writes/ingest``     ingest 单文件（路径白名单、写前备份、写后回读）
- ``writes/import_files`` 导入目录扫描预览 / 确认写入（P4.6）
- ``writes/vision``     读图 → 数据块、收件箱归档 / 缩略图
- ``writes/keepstrong`` 练练写回（W17：设重量 / 记体征 / 排课 / 模板 / 计划命令；写回不落库）
- ``writes/keepstrong_sync`` 练练 → 复盘 md（D1：``keepstrong --write`` 同源；不写库）
- ``writes/daily_pull`` 夜间采集拉齐（D6：``daily-pull --apply`` 同源；G1）
- ``writes/drafts``     候选草稿落收件箱（E1 / FR-K3：promise / three-things / improve；不入库）
- ``writes/paths``      学习路径单元勾选（LP-N1：写 ``02-课程体系.md``；不入库）

``confirm`` 分派走 ``writes.base`` 的注册表（``@register(action, needs=...)``）。
"""
from __future__ import annotations

from . import writes as _writes  # noqa: F401  （导入即登记全部动作）
from .writes.base import (
    TOKEN_TTL_S,
    TokenStore,
    confirm,
    registered_actions,
)
from .writes.cards import review_card
from .writes.clickup import (
    MAX_BATCH,
    plan_clickup_habit,
    plan_clickup_pull,
    plan_task_batch,
    plan_task_create,
    plan_task_status,
)
from .writes.daily_pull import plan_daily_pull
from .writes.drafts import (
    plan_improve_draft,
    plan_promise_draft,
    plan_three_things_draft,
)
from .writes.experiments import plan_experiment_adopt, plan_minimal_plan_adopt
from .writes.habits import plan_habits_sync
from .writes.import_files import plan_import_files
from .writes.ingest import plan_ingest
from .writes.keepstrong import (
    plan_ks_create_template,
    plan_ks_log_body,
    plan_ks_plan_command,
    plan_ks_replace_template_actions,
    plan_ks_schedule,
    plan_ks_set_weight,
)
from .writes.keepstrong_sync import plan_keepstrong_sync
from .writes.paths import plan_path_toggle, toggle_path_unit
from .writes.review_md import plan_ai_draft, plan_finalize
from .writes.vision import (
    MAX_IMAGE_BYTES,
    MAX_IMAGES,
    confirm_intake_preview,
    inbox_image,
    intake_preview,
    list_inbox,
    plan_inbox_archive,
    plan_vision,
)

__all__ = [
    "MAX_BATCH", "MAX_IMAGES", "MAX_IMAGE_BYTES", "TOKEN_TTL_S", "TokenStore", "confirm",
    "confirm_intake_preview", "inbox_image", "intake_preview", "list_inbox", "plan_ai_draft",
    "plan_clickup_habit", "plan_clickup_pull",
    "plan_finalize",
    "plan_daily_pull", "plan_experiment_adopt", "plan_habits_sync", "plan_improve_draft",
    "plan_inbox_archive",
    "plan_import_files", "plan_minimal_plan_adopt",
    "plan_ingest",
    "plan_keepstrong_sync",
    "plan_ks_create_template",
    "plan_ks_log_body", "plan_ks_plan_command", "plan_ks_replace_template_actions",
    "plan_ks_schedule", "plan_ks_set_weight", "plan_path_toggle", "plan_promise_draft",
    "plan_task_batch",
    "plan_task_create",
    "plan_task_status", "plan_three_things_draft", "plan_vision", "registered_actions",
    "review_card", "toggle_path_unit",
]

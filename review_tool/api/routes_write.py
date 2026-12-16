"""Web 看板路由：P2 写操作第一批（W9）。**仅 ``serve --enable-write`` 时挂载**。

两段式确认流：
1. ``POST /api/write/<动作>/plan`` → 预览 + 一次性 token + 等价 CLI（不写任何东西）
   动作：habits-sync / ai-draft / finalize（W9）· task-create / task-status / ingest（W10）·
   vision / inbox-archive / clickup-pull（W11）· ks-set-weight / ks-log-body / ks-schedule /
   ks-create-template / ks-replace-template-actions / ks-plan-command（W17，练练写回不落库）·
   clickup-habit（B15，代勾「练练健身」习惯，不写 habit_logs）·
   keepstrong-sync（D1，练练 → 复盘 md，不写库；≠ ks_* App 写回）·
   daily-pull（D6，夜间采集拉齐 = CLI --apply；会打网写库）·
   promise-draft / three-things-draft / improve-draft（E1 / FR-K3，候选草稿落收件箱，不入库）·
   import-files（P4.6，扫描 local/import 预览/确认写入 md + data_sources）；
   ``GET /api/write/inbox`` 只读列收件箱图片
2. ``POST /api/write/confirm``（JSON ``{"token": ...}``）→ 执行预览过的内容，写后回读校验

全部是 POST：受 ``app.host_origin_guard`` 的 Host / Origin 校验；confirm 要求 JSON 体，
跨站表单无法构造（非简单请求触发 CORS 预检，而本服务不发 CORS 头）。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from . import write_ops as wo
from .queries import readonly


class PlanOut(BaseModel):
    action: str
    token: str
    expires_in: int
    cli: str
    preview: dict[str, Any]


class ConfirmIn(BaseModel):
    token: str


class TaskCreateIn(BaseModel):
    name: str
    list_id: str | None = None


class TaskStatusIn(BaseModel):
    task_id: str
    status: str
    name: str | None = None


class IngestIn(BaseModel):
    path: str | None = None
    date: str | None = None
    allow_ai_draft: bool = False


class UploadIn(BaseModel):
    name: str | None = None
    data: str = Field(..., max_length=12_000_000)  # base64 或 data URL；服务端按文件头判类型、限大小


class VisionIn(BaseModel):
    date: str
    kind: str = "auto"  # auto|diet|sleep|screen|mi-sleep|screen-day|screen-apps
    uploads: list[UploadIn] = Field(default_factory=list, max_length=6)
    inbox: list[str] = Field(default_factory=list, max_length=20)


class InboxArchiveIn(BaseModel):
    date: str
    files: list[str]


class ClickupPullIn(BaseModel):
    days: int = 14


class BatchItemIn(BaseModel):
    task_id: str
    name: str | None = None


class TaskBatchIn(BaseModel):
    items: list[BatchItemIn]
    status: str = "complete"


# W17：练练写回（写回不落库）
class KsSetWeightIn(BaseModel):
    action_id: str
    weight: str | float | int | None = None
    weight_unit: str | None = None
    template_id: str | None = None
    right_weight: str | float | int | None = None


class KsLogBodyIn(BaseModel):
    metric: str
    value: str | float | int
    day: str | None = None
    unit: str | None = None


class KsScheduleIn(BaseModel):
    day: str
    name: str
    actions: list[dict[str, Any]]


class KsCreateTemplateIn(BaseModel):
    name: str
    actions: list[dict[str, Any]]
    template_id: str | None = None


class KsReplaceTemplateActionsIn(BaseModel):
    template_id: str
    actions: list[dict[str, Any]]


class KsPlanCommandIn(BaseModel):
    running_plan_id: str
    command: str
    extra: dict[str, Any] | None = None


class ConfirmOut(BaseModel):
    action: str
    date: str
    cli: str
    result: dict[str, Any]


class ClickupHabitIn(BaseModel):
    habit: str = "lianlian"
    date: str | None = None


class KeepstrongSyncIn(BaseModel):
    date: str | None = None


class DailyPullIn(BaseModel):
    date: str | None = None


class DraftIn(BaseModel):
    date: str | None = None


class ExperimentAdoptIn(BaseModel):
    proposal: dict[str, Any]
    activate: bool = False
    date: str | None = None


class MinimalPlanAdoptIn(BaseModel):
    goals: list[dict[str, Any]]
    reasons: list[str] | None = None
    date: str | None = None


class ImportFilesIn(BaseModel):
    import_dir: str | None = None


class PathToggleIn(BaseModel):
    module_id: str
    unit_id: str
    done: bool | None = None
    redo: bool | None = None
    dry_run: bool = True


class PathTogglePlanIn(BaseModel):
    key: str
    module_id: str
    unit_id: str
    done: bool | None = None
    redo: bool | None = None


class CardReviewIn(BaseModel):
    rating: str
    reviewed_on: str | None = None


def build_router(*, db_path: str | None = None, fetch=None, env=None, client=None,
                 mode: str | None = None, backup_dir: str | None = None,
                 tokens: wo.TokenStore | None = None, cu_client=None,
                 pull_fetch=None, ks_client=None,
                 paths_dir: str | None = None) -> APIRouter:
    # pull_fetch(list_id, key) -> tasks：clickup-pull 用（与 habits 的 fetch(path, key) 签名不同）
    # 容器路由：既挂 /api/write/*，也挂 LP-N1 的 /api/paths/{key}/toggle
    root = APIRouter()
    router = APIRouter(prefix="/api/write", tags=["write"])
    store = tokens or wo.TokenStore()

    @router.post("/habits-sync/plan", response_model=PlanOut)
    def plan_habits(date: str | None = Query(default=None)) -> dict[str, Any]:
        return wo.plan_habits_sync(store, date, fetch=fetch, env=env)

    @router.post("/ai-draft/plan", response_model=PlanOut)
    def plan_ai(date: str | None = Query(default=None)) -> dict[str, Any]:
        with readonly(db_path) as conn:
            return wo.plan_ai_draft(store, conn, date, client=client, mode=mode)

    @router.post("/finalize/plan", response_model=PlanOut)
    def plan_final(date: str = Query(...)) -> dict[str, Any]:
        return wo.plan_finalize(store, date)

    @router.post("/task-create/plan", response_model=PlanOut)
    def plan_task_create(body: TaskCreateIn) -> dict[str, Any]:
        return wo.plan_task_create(store, body.name, body.list_id, env=env)

    @router.post("/task-status/plan", response_model=PlanOut)
    def plan_task_status(body: TaskStatusIn) -> dict[str, Any]:
        return wo.plan_task_status(store, body.task_id, body.status, name=body.name, env=env)

    # W12：批量改状态（一次预览 + 一个 token 对应一批）
    @router.post("/task-batch/plan", response_model=PlanOut)
    def plan_task_batch(body: TaskBatchIn) -> dict[str, Any]:
        return wo.plan_task_batch(store, [i.model_dump() for i in body.items], body.status, env=env)

    @router.post("/ingest/plan", response_model=PlanOut)
    def plan_ingest(body: IngestIn) -> dict[str, Any]:
        return wo.plan_ingest(store, path=body.path, day=body.date,
                              allow_ai_draft=body.allow_ai_draft)

    # P4.6：导入通道（扫描 import 目录 → 预览 → confirm 写 md + data_sources）
    @router.post("/import-files/plan", response_model=PlanOut)
    def plan_import_files(body: ImportFilesIn) -> dict[str, Any]:
        return wo.plan_import_files(
            store, import_dir=body.import_dir, db_path=db_path,
        )

    # W11 / FR-I2：读图日流程（vision → 写 md 数据块）+ 收件箱归档；clickup-pull 快照
    @router.get("/inbox")
    def get_inbox() -> dict[str, Any]:
        return wo.list_inbox()

    # W12：收件箱缩略图（只读；_inbox_file 只收文件名 + realpath 限定收件箱顶层 + magic 嗅探）
    @router.get("/inbox/image")
    def get_inbox_image(name: str = Query(...)) -> FileResponse:
        path, media = wo.inbox_image(name)
        return FileResponse(path, media_type=media, headers={"Cache-Control": "no-store",
                                                             "X-Content-Type-Options": "nosniff"})

    @router.post("/vision/plan", response_model=PlanOut)
    def plan_vision(body: VisionIn) -> dict[str, Any]:
        return wo.plan_vision(store, body.date, kind=body.kind,
                              uploads=[u.model_dump() for u in body.uploads],
                              inbox=body.inbox, client=client, mode=mode)

    @router.post("/inbox-archive/plan", response_model=PlanOut)
    def plan_archive(body: InboxArchiveIn) -> dict[str, Any]:
        return wo.plan_inbox_archive(store, body.date, body.files)

    @router.post("/clickup-pull/plan", response_model=PlanOut)
    def plan_pull(body: ClickupPullIn) -> dict[str, Any]:
        return wo.plan_clickup_pull(store, days=body.days, env=env, fetch=pull_fetch, db_path=db_path)

    # B15：代勾 ClickUp「练练健身」习惯（只写 ClickUp；不写 habit_logs / 训练表）
    @router.post("/clickup-habit/plan", response_model=PlanOut)
    def plan_habit(body: ClickupHabitIn) -> dict[str, Any]:
        return wo.plan_clickup_habit(store, habit=body.habit, day=body.date,
                                     env=env, fetch=fetch, ks_client=ks_client)

    # D1：练练 → 复盘 md（≠ ks_* App 写回；不写库；入库另走 ingest）
    @router.post("/keepstrong-sync/plan", response_model=PlanOut)
    def plan_ks_sync(body: KeepstrongSyncIn) -> dict[str, Any]:
        return wo.plan_keepstrong_sync(store, day=body.date, env=env, ks_client=ks_client)

    # D6：夜间 daily-pull（薄封装 CLI --apply；plan 零副作用）
    @router.post("/daily-pull/plan", response_model=PlanOut)
    def plan_daily_pull(body: DailyPullIn) -> dict[str, Any]:
        return wo.plan_daily_pull(store, day=body.date)

    # E1 / FR-K3：候选草稿落收件箱（plan 内存渲染零写盘；confirm 写收件箱 md，不入库）
    @router.post("/promise-draft/plan", response_model=PlanOut)
    def plan_promise(body: DraftIn) -> dict[str, Any]:
        return wo.plan_promise_draft(store, day=body.date, env=env, fetch=fetch)

    @router.post("/three-things-draft/plan", response_model=PlanOut)
    def plan_three_things(body: DraftIn) -> dict[str, Any]:
        return wo.plan_three_things_draft(store, day=body.date, env=env, fetch=fetch)

    @router.post("/improve-draft/plan", response_model=PlanOut)
    def plan_improve(body: DraftIn) -> dict[str, Any]:
        with readonly(db_path) as conn:
            return wo.plan_improve_draft(store, day=body.date, conn=conn)

    # P7.4：采纳实验 / 最小目标集
    @router.post("/experiment-adopt/plan", response_model=PlanOut)
    def plan_experiment(body: ExperimentAdoptIn) -> dict[str, Any]:
        return wo.plan_experiment_adopt(
            store, body.proposal, activate=body.activate, day=body.date,
        )

    @router.post("/minimal-plan-adopt/plan", response_model=PlanOut)
    def plan_minimal(body: MinimalPlanAdoptIn) -> dict[str, Any]:
        return wo.plan_minimal_plan_adopt(
            store, body.goals, day=body.date, reasons=body.reasons,
        )

    # W17：练练写回（写回不落库；预览零网络写，确认才 POST）
    @router.post("/ks-set-weight/plan", response_model=PlanOut)
    def plan_ks_weight(body: KsSetWeightIn) -> dict[str, Any]:
        return wo.plan_ks_set_weight(store, body.action_id, body.weight,
                                     weight_unit=body.weight_unit,
                                     template_id=body.template_id,
                                     right_weight=body.right_weight, env=env)

    @router.post("/ks-log-body/plan", response_model=PlanOut)
    def plan_ks_log(body: KsLogBodyIn) -> dict[str, Any]:
        return wo.plan_ks_log_body(store, body.metric, body.value, day=body.day,
                                   unit=body.unit, env=env)

    @router.post("/ks-schedule/plan", response_model=PlanOut)
    def plan_ks_schedule(body: KsScheduleIn) -> dict[str, Any]:
        return wo.plan_ks_schedule(store, body.day, body.name, body.actions, env=env)

    @router.post("/ks-create-template/plan", response_model=PlanOut)
    def plan_ks_tpl(body: KsCreateTemplateIn) -> dict[str, Any]:
        return wo.plan_ks_create_template(store, body.name, body.actions,
                                         template_id=body.template_id, env=env)

    @router.post("/ks-replace-template-actions/plan", response_model=PlanOut)
    def plan_ks_tpl_replace(body: KsReplaceTemplateActionsIn) -> dict[str, Any]:
        return wo.plan_ks_replace_template_actions(store, body.template_id, body.actions, env=env)

    @router.post("/ks-plan-command/plan", response_model=PlanOut)
    def plan_ks_cmd(body: KsPlanCommandIn) -> dict[str, Any]:
        return wo.plan_ks_plan_command(store, body.running_plan_id, body.command,
                                       extra=body.extra, env=env)

    @router.post("/confirm", response_model=ConfirmOut)
    def post_confirm(body: ConfirmIn) -> dict[str, Any]:
        return wo.confirm(store, body.token, db_path=db_path, backup_dir=backup_dir,
                          env=env, cu_client=cu_client, ks_client=ks_client)

    @router.post("/quick-entry/preview")
    def post_quick_entry_preview(
        text: str = Query(...),
        date: str | None = Query(default=None),
    ) -> dict[str, Any]:
        """D2：一句话快速录入预览（只读解析与 diff，不写入）。"""
        import datetime as _dt

        from ..pipeline.quick_entry import preview_quick_entry

        day = date or _dt.date.today().isoformat()
        return preview_quick_entry(text, day)

    # LP-N1：WriteFlow plan（与直写 /api/paths/{key}/toggle 并存）
    @router.post("/path-toggle/plan", response_model=PlanOut)
    def plan_path_toggle(body: PathTogglePlanIn) -> dict[str, Any]:
        return wo.plan_path_toggle(
            store,
            body.key,
            body.module_id,
            body.unit_id,
            done=body.done,
            redo=body.redo,
            paths_dir=paths_dir,
        )

    paths_write = APIRouter(prefix="/api", tags=["paths-write"])

    @paths_write.post("/paths/{key}/toggle")
    def post_path_toggle(key: str, body: PathToggleIn) -> dict[str, Any]:
        """受控勾选学习路径单元；默认 dry_run=true 只返回行级 diff。"""
        return wo.toggle_path_unit(
            key,
            body.module_id,
            body.unit_id,
            done=body.done,
            redo=body.redo,
            dry_run=body.dry_run,
            paths_dir=paths_dir,
            backup_dir=backup_dir,
        )

    @paths_write.post("/cards/{card_key}/review")
    def post_card_review(card_key: str, body: CardReviewIn) -> dict[str, Any]:
        """卡片翻卡评分（LP-N2）；写 ``learning_cards`` + ``card_reviews``。"""
        return wo.review_card(
            card_key,
            body.rating,
            db_path=db_path,
            reviewed_on=body.reviewed_on,
        )

    root.include_router(router)
    root.include_router(paths_write)
    return root

"""ClickUp → 复盘素材简报（只读管道，v1.6.0）。

用法:
    python -m review_tool clickup                    # 取今天的，落 收件箱/
    python -m review_tool clickup 2026-10-14         # 取指定日期
    python -m review_tool clickup 2026-10-14 --stdout   # 只打印，不落文件
    python -m review_tool clickup --out DIR          # 换输出目录
    python -m review_tool clickup --list <CLICKUP_LIST_ID>   # 只取指定 list（可重复，ID 见 config.LIST_*）
    python -m review_tool clickup --with-habits      # 素材附习惯状态，并同步 habit_logs
    python -m review_tool clickup --no-fillin        # 不拉主观填充卡段

三条边界（改本模块前先看）
--------------------------
1. **素材通道默认只读**。只 GET ClickUp 任务：不回写 ClickUp、不参与四维评分。
   四维分只由 ``config.SCORE_THRESHOLDS`` + 复盘 md 的数据块决定。
   **例外（v1.15.0）**：``--with-habits`` 会把习惯状态写入 ``habit_logs``
   （唯一 ClickUp→库写方向；与 ``clickup-push`` 互不干扰）。
2. **日期看 ``date_closed``**。「某天完成了什么」按**实际完成时刻**（东八区）归日，
   不看 ``due_date``（那是计划日）—— 否则「今天做完的昨天到期任务」会被算到昨天。
   唯一例外是 **「次日早上补勾」回拨**（v1.12.0，见 ``config.CLICKUP_REBATE``）：
   前一天到期、次日早上才勾掉的那几条，归到 ``due_date`` 那天 —— 因为用户的实际
   习惯是「当天做完、次日早上一起勾」，纯按 ``date_closed`` 会把前一天的事
   系统性记到第二天。回拨条件很窄（早上窗口 + due 恰在前 N 天内），
   不会把迁移时整批关闭的历史任务拉回来。素材里回拨过的条目会**显式标注**。
3. **两套打卡体系不许混**。ClickUp「习惯与打卡」的勾选是**行为习惯**（→ ``habit_logs``），
   与复盘 md「一、日常打卡」的补剂 / 护肤（``personal_tracks``）不是一回事。
   本模块产出的素材**故意不使用 ``- [x]`` 勾选语法**，从格式上杜绝被误读成打卡。

产出的是一份**素材**（不是复盘成品），默认落 ``每日复盘/收件箱/``（该目录不参与
ingest 扫描，所以不会被当成待入库的复盘自动吃进去）。

退出码：0 = 成功；1 = 取数失败（网络 / 认证）；2 = 用法错误或凭据缺失 / 集成关闭。

HTTP / 凭据已迁 ``review_tool.integrations.clickup``；本模块保留归日 / 选取 / 渲染 / CLI。
"""
from __future__ import annotations

import datetime
import os
import re
import sys
import urllib.error

from ..config import (
    CLICKUP_BACKFILL_PREFIX,
    CLICKUP_BASE_URL,
    CLICKUP_DAILY_IDS,
    CLICKUP_INBOX_PREFIX,
    CLICKUP_LIST_META,
    CLICKUP_MCP_PATH,
    CLICKUP_REBATE,
    CLICKUP_TIMEOUT_S,
    CLICKUP_TZ_HOURS,
    FILLIN_FIELDS,
    FILLIN_TASK_PREFIX,
    FILLIN_TEMPLATE_KEYS,
    HABITS,
    HABITS_LIST_ID,
    INBOX_DIR,
    LIST_FILLIN,
    WEEKDAY_CN,
)
from ..core.habits import resolve_habit
from ..integrations.clickup import CredError, fetch_tasks
from ..integrations.clickup import load_creds as _load_creds
from ..integrations.clickup.client import MAX_PAGES, PAGE_SIZE  # noqa: F401 — 兼容 cu.PAGE_SIZE
from ..integrations.flags import IntegrationDisabled, require_enabled

# 端点来自 config（← SETTINGS ← .env），⛔ 不再写死；可用 ``CLICKUP_BASE_URL`` 覆盖
# 兼容别名（I7：编排层不再直调 http_*；API_BASE 仅兼容旧测试/脚本）
API_BASE = CLICKUP_BASE_URL


def load_creds(env=None, path: str | None = None) -> tuple[str, str | None]:
    """兼容旧测试：默认 path 走本模块 ``CLICKUP_MCP_PATH``（可 patch）。"""
    return _load_creds(
        env=env,
        path=CLICKUP_MCP_PATH if path is None else path,
    )

# 同一分钟内这么多条「完成」= 多半是批量改状态（迁移 / 整批关闭），不是逐条做完
# （实例：2026-10-13 有 114 条集中在 11:17–11:18 关闭）。素材里要出提示，防误读。
BULK_HINT_MIN = 10


# --------------------------------------------------------------------- 时间
def _tz(tz_hours: int | None = None) -> datetime.timezone:
    return datetime.timezone(
        datetime.timedelta(hours=CLICKUP_TZ_HOURS if tz_hours is None else tz_hours))


def day_of(ms, *, tz_hours: int | None = None) -> str:
    """ClickUp 的 UTC 毫秒时间戳 -> 东八区 ``YYYY-MM-DD``。"""
    return datetime.datetime.fromtimestamp(int(ms) / 1000, _tz(tz_hours)).strftime("%Y-%m-%d")


def clock_of(ms, *, tz_hours: int | None = None) -> str:
    """同 ``day_of``，但输出 ``HH:MM``（素材里标完成时刻用）。"""
    return datetime.datetime.fromtimestamp(int(ms) / 1000, _tz(tz_hours)).strftime("%H:%M")


# --------------------------------------------------- 归日：「次日早上补勾」回拨
def _rebate_rule(rule: dict | None = None) -> dict:
    return CLICKUP_REBATE if rule is None else rule


def rebate_target(t: dict, *, tz_hours: int | None = None, rule: dict | None = None) -> str | None:
    """若该任务属「次日早上补勾」，返回应归入的日期（``due_date`` 那天）；否则 ``None``。

    三条全满足才回拨（宁少勿多，理由见 ``config.CLICKUP_REBATE``）：
    ① 完成时刻早于当天 ``morning_hour`` 点；② 有 ``due_date``；
    ③ ``due`` 的日期 = 完成日 − N 天且 ``1 <= N <= lookback_days``。
    ``morning_hour`` 或 ``lookback_days`` 设为 0 = 关闭回拨。
    """
    r = _rebate_rule(rule)
    hour = int(r.get("morning_hour") or 0)
    back = int(r.get("lookback_days") or 0)
    if hour <= 0 or back <= 0:
        return None
    closed, due = t.get("date_closed"), t.get("due_date")
    if not closed or not due:
        return None
    c = datetime.datetime.fromtimestamp(int(closed) / 1000, _tz(tz_hours))
    d = datetime.datetime.fromtimestamp(int(due) / 1000, _tz(tz_hours))
    if c.hour >= hour:
        return None
    gap = (c.date() - d.date()).days
    if 1 <= gap <= back:
        return d.strftime("%Y-%m-%d")
    return None


def completion_day(
    t: dict, *, tz_hours: int | None = None, rule: dict | None = None
) -> str | None:
    """已完成任务的**归属日**：默认 ``date_closed`` 那天，命中回拨则取 ``due_date`` 那天。

    未完成（无 ``date_closed``）返回 ``None`` —— 此前这里直接取
    ``t["date_closed"]`` 再 ``int(None)``，一个未关闭的任务就会让整批拉取崩掉
    （实测 692 条已完成里有 12 条缺 ``date_closed``）。
    """
    if not t.get("date_closed"):
        return None
    return rebate_target(t, tz_hours=tz_hours, rule=rule) or day_of(
        t["date_closed"], tz_hours=tz_hours)


# 凭据 / HTTP：见 ``review_tool.integrations.clickup``（此处再导出供旧导入）

# --------------------------------------------------------------------- 选数
def _name(t: dict) -> str:
    return (t.get("name") or "(未命名)").strip()


def _status(t: dict) -> str:
    st = t.get("status")
    return (st or {}).get("status", "") if isinstance(st, dict) else str(st or "")


def _status_type(t: dict) -> str:
    st = t.get("status")
    if isinstance(st, dict):
        return str(st.get("type") or "").lower()
    return ""


def select_completed(tasks: list[dict], day: str, *, tz_hours: int | None = None,
                     rule: dict | None = None) -> list[dict]:
    """当日完成：归属日（``date_closed``，含「次日早上补勾」回拨）落在 ``day``，
    按完成时刻升序；带 ``CLICKUP_BACKFILL_PREFIX`` 的历史补录不计入。"""
    hit = [t for t in tasks
           if t.get("date_closed")
           and not (t.get("name") or "").startswith(CLICKUP_BACKFILL_PREFIX)
           and completion_day(t, tz_hours=tz_hours, rule=rule) == day]
    return sorted(hit, key=lambda t: int(t["date_closed"]))


def select_due_open(tasks: list[dict], day: str, *, tz_hours: int | None = None) -> list[dict]:
    """当日到期但**未完成**：``due_date`` 落在 ``day`` 且没有 ``date_closed``。

    只作参考（提醒「计划了没做」），**不是**完成证据，别拿它当「今天做了什么」。
    """
    hit = []
    for t in tasks:
        if t.get("date_closed"):
            continue
        due = t.get("due_date")
        if due and day_of(due, tz_hours=tz_hours) == day:
            hit.append(t)
    return sorted(hit, key=lambda t: int(t["due_date"]))


_IN_PROGRESS_NAMES = ("进行中", "in progress", "in_progress", "doing", "wip")


def select_in_progress(tasks: list[dict], day: str = "", *, tz_hours: int | None = None) -> list[dict]:
    """进行中：未关闭，且状态名为进行中类，或 ClickUp ``status.type == custom``。"""
    _ = (day, tz_hours)  # 签名与其它选取器对齐；进行中看状态不看归日
    hit = []
    for t in tasks:
        if t.get("date_closed"):
            continue
        name = _status(t).lower()
        if _status_type(t) == "custom" or any(k in name for k in _IN_PROGRESS_NAMES):
            hit.append(t)
    return sorted(hit, key=lambda t: (t.get("name") or ""))

def select_overdue(tasks: list[dict], day: str, *, tz_hours: int | None = None) -> list[dict]:
    """逾期：未关闭，且 ``due_date`` 归日 **早于** ``day``。"""
    hit = []
    for t in tasks:
        if t.get("date_closed"):
            continue
        due = t.get("due_date")
        if due and day_of(due, tz_hours=tz_hours) < day:
            hit.append(t)
    return sorted(hit, key=lambda t: int(t["due_date"]))


def select_cross_day_open(tasks: list[dict], day: str, *, tz_hours: int | None = None) -> list[dict]:
    """跨天未闭合：未关闭，且创建日早于 ``day``（拖了多天仍挂着）。"""
    hit = []
    for t in tasks:
        if t.get("date_closed"):
            continue
        created = t.get("date_created")
        if created and day_of(created, tz_hours=tz_hours) < day:
            hit.append(t)
    return sorted(hit, key=lambda t: int(t.get("date_created") or 0))


def _task_is_closed(t: dict) -> bool:
    """任务是否已关闭（含 date_closed / status.type / status 名）。"""
    if t.get("date_closed"):
        return True
    st = t.get("status")
    if isinstance(st, dict):
        if (st.get("type") or "").strip().lower() == "closed":
            return True
        if (st.get("status") or "").strip().lower() == "complete":
            return True
    return False


def select_habits(tasks: list[dict], *, items: list[dict] | None = None) -> list[dict]:
    """从任务列表筛出 ``HABITS`` 能归一化到的项，**含未完成**。

    返回 ``[{habit_key, label, name, done, status, task}, ...]``，
    按 habit_key 排序。同一 key 多条任务都保留（调用方按日归并）。
    """
    catalog = items if items is not None else HABITS
    out: list[dict] = []
    for t in tasks:
        # 历史补录（API 不能回填 date_closed）带 [补录 前缀，不得计入当日习惯快照
        if _name(t).startswith(CLICKUP_BACKFILL_PREFIX):
            continue
        spec = resolve_habit(_name(t), items=catalog)
        if spec is None:
            continue
        out.append({
            "habit_key": spec["key"],
            "label": spec["label"],
            "name": _name(t),
            "done": _task_is_closed(t),
            "status": _status(t),
            "task": t,
        })
    return sorted(out, key=lambda h: (h["habit_key"], h["name"]))


# -------------------------------------------------------- 主观填充卡（v1.108.0）
# 任务名格式：`填充卡 YYYY-MM-DD`；日期从**任务名**取，不看 due_date / date_closed
# （填充卡不是「完成的行为流水」，它是当日的主观填报容器，可能一直开着）。
_FILLIN_DATE_RE = re.compile(
    r"(?:^|\s)" + re.escape(FILLIN_TASK_PREFIX) + r"\s+(\d{4}-\d{2}-\d{2})(?:\s|$)"
)


def fillin_date(t: dict) -> str | None:
    """从填充卡任务名里取归属日；不匹配返回 None。"""
    m = _FILLIN_DATE_RE.search(_name(t))
    return m.group(1) if m else None


def parse_fillin(tasks: list[dict], day: str) -> dict | None:
    """取目标日的填充卡，解析 description 的 `key: value` 行为字段字典。

    返回 ``{"task": t, "fields": {字段中文名: 值}, "missing": [...], "raw": str}``；
    无匹配任务返回 ``None``。三条口径：
    ① 缺字段**留空**，⛔ 不估、不填 0；
    ② 只认 ``FILLIN_FIELDS`` 映射的 key（大小写/中英文别名），其余行忽略；
    ③ 同一 key 多行以**最后一行**为准（用户在卡上就地补填时通常改末尾）。
    """
    hits = [t for t in tasks if fillin_date(t) == day]
    if not hits:
        return None
    # 同名多张时取日期最新的任务（按 date_updated，缺失按创建/0）
    t = max(hits, key=lambda x: int(x.get("date_updated") or x.get("date_created") or 0))
    raw = str(t.get("description") or "")
    fields: dict[str, str] = {}
    for line in raw.splitlines():
        if ":" not in line and "：" not in line:
            continue
        k, _, v = line.replace("：", ":").partition(":")
        key = k.strip().lower()
        field = FILLIN_FIELDS.get(key)
        if field:
            fields[field] = v.strip()
    missing = [k for k in FILLIN_TEMPLATE_KEYS if not fields.get(k)]
    return {"task": t, "fields": fields, "missing": missing, "raw": raw}


def render_fillin(fillin: dict | None, day: str) -> str:
    """渲染「主观填充卡」素材段。缺项标注待补；不使用勾选语法。"""
    lines = [
        "## 主观填充卡（主观填报 · 需回填 md 数据块）",
        "",
        f"> 目标日 **{day}** · source: ClickUp list「每日填充卡」。"
        "这是**主观填报**，不是行为证据：⛔ 不直接入库、不参与四维评分，"
        "须由复盘流程回填 md 数据块后再 `ingest`（G1）。",
        "",
    ]
    if fillin is None:
        lines += ["> （该日无填充卡任务；主观项仍可对话投递）", ""]
        return "\n".join(lines)
    t = fillin["task"]
    lines += [f"> 任务：`{_name(t)}`（id `{t.get('id', '')}`）", ""]
    lines += ["| 字段 | 填报值 |", "| --- | --- |"]
    for k in FILLIN_TEMPLATE_KEYS:
        v = fillin["fields"].get(k, "")
        lines.append(f"| {k} | {v if v else '（未填）'} |")
    lines += [""]
    if fillin["missing"]:
        lines += [
            f"> ⚠️ 未填 {len(fillin['missing'])} 项：{'、'.join(fillin['missing'])}"
            " —— 留空，**不要估算**；用户补填后重跑 `clickup` 命令即可。",
            "",
        ]
    return "\n".join(lines)


def collect(day: str, list_ids=None, *, key: str = "", fetch=None,
            meta: dict | None = None, timeout: float = CLICKUP_TIMEOUT_S) -> list[dict]:
    """按 list 汇总某天的素材。

    返回 ``[{id, name, role, done, open, in_progress, overdue, cross_day}]``。
    """
    ids = CLICKUP_DAILY_IDS if list_ids is None else tuple(list_ids)
    meta = CLICKUP_LIST_META if meta is None else meta
    groups = []
    for lid in ids:
        info = meta.get(lid) or {}
        tasks = fetch_tasks(lid, key, fetch=fetch, timeout=timeout)
        groups.append({
            "id": lid,
            "name": info.get("name") or lid,
            "role": info.get("role") or "",
            "done": select_completed(tasks, day),
            "open": select_due_open(tasks, day),
            "in_progress": select_in_progress(tasks, day),
            "overdue": select_overdue(tasks, day),
            "cross_day": select_cross_day_open(tasks, day),
        })
    return groups


# --------------------------------------------------------------------- 渲染
def bulk_hint(groups: list[dict], *, min_count: int = BULK_HINT_MIN) -> str | None:
    """同一分钟内大量「完成」→ 提示疑似批量改状态；无异常返回 None。

    为什么需要：迁移或整批关闭会让某天凭空多出上百条同时刻完成的记录
    （实例 2026-10-13：114 条挤在 11:17–11:18）。素材本身如实呈现，
    但**必须**附一句提示，否则会被读成「那天一口气干了 114 件事」。
    """
    buckets: dict[str, int] = {}
    for g in groups:
        for t in g["done"]:
            c = clock_of(t["date_closed"])
            buckets[c] = buckets.get(c, 0) + 1
    if not buckets:
        return None
    clock, n = max(buckets.items(), key=lambda kv: kv[1])
    if n < min_count:
        return None
    return (f"⚠️ 当日有 {n} 条任务在同一分钟（{clock}）被标记完成 —— 疑似**批量改状态**"
            "（迁移 / 整批关闭），不宜解读为「逐条完成」；请结合复盘 md 的实际记录判断。")


def render(day: str, groups: list[dict], *, generated_at: str | None = None,
           workspace: str | None = None, fillin: dict | None = None,
           with_fillin: bool = False) -> str:
    """把汇总结果渲染成素材简报 md。

    ⛔ 刻意不用 ``- [x]`` 勾选语法：ClickUp 习惯与复盘 md「一、日常打卡」的
    补剂 / 护肤是两套体系，格式上要一眼能分开。
    """
    try:
        wd = WEEKDAY_CN[datetime.date.fromisoformat(day).weekday()]
    except ValueError:
        wd = ""
    stamp = generated_at or datetime.datetime.now().strftime("%Y-%m-%d %H:%M")

    lines = [f"# ClickUp 素材 · {day}（星期{wd}）" if wd else f"# ClickUp 素材 · {day}", ""]
    lines += [
        "> ⚠️ **这是素材，不是复盘成品** —— 由 `python -m review_tool clickup` 自动生成。",
        "> ClickUp 是行为跟踪的**执行层**，只提供「今天干了什么」的证据："
        "**不参与四维评分**。习惯依从率另走 `habit_logs`（`--with-habits` / `habits --sync`）。",
        "> ⛔ 「习惯与打卡」的勾选属**行为习惯**，**不得**写进复盘 md 的「一、日常打卡」"
        "（那一节只收补剂 / 护肤，混进去会污染 `personal_tracks` 依从率）。",
        "> 归日口径：按 `date_closed`（实际完成时刻，东八区）归日；"
        "**「次日早上补勾」的条目回拨到 `due_date` 那天**（条件见 `config.CLICKUP_REBATE`），"
        "回拨过的条目标注「次日补勾」。",
        "",
        f"- 生成时间：{stamp}",
    ]
    src = "ClickUp" + (f" · 工作区 {workspace}" if workspace else "")
    lines += [f"- 数据来源：{src}", ""]

    lines += [
        "| 分组 | 当日完成 | 到期未完成 | 进行中 | 逾期 | 跨天未闭合 |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for g in groups:
        lines.append(
            f"| {g['name']} | {len(g['done'])} | {len(g['open'])} | "
            f"{len(g.get('in_progress') or [])} | {len(g.get('overdue') or [])} | "
            f"{len(g.get('cross_day') or [])} |"
        )
    lines += [
        "",
        f"- **当日完成合计**：{sum(len(g['done']) for g in groups)} 条",
    ]
    rebated = [t for g in groups for t in g["done"] if rebate_target(t)]
    if rebated:
        lines.append(
            f"  - 其中 **{len(rebated)} 条为「次日早上补勾」回拨**"
            "（当天做的、次日早上才勾，已归到 `due_date` 那天）")
    lines += [""]

    hint = bulk_hint(groups)
    if hint:
        lines += [f"> {hint}", ""]

    def _section(title: str, items: list[dict], *, note: str = "") -> None:
        if not items:
            return
        lines.append(f"**{title} {len(items)} 条**" + (f"（{note}）" if note else ""))
        lines.append("")
        for t in items:
            due = t.get("due_date")
            due_s = f" · 到期 {day_of(due)}" if due else ""
            lines.append(f"- {_name(t)}（状态 {_status(t) or '未知'}{due_s}）")
        lines.append("")

    for g in groups:
        role = f" · {g['role']}" if g["role"] else ""
        lines += [f"## {g['name']}{role}", ""]
        if g["done"]:
            lines.append(f"**当日完成 {len(g['done'])} 条**")
            lines.append("")
            for t in g["done"]:
                when = clock_of(t["date_closed"])
                reb = rebate_target(t)
                st = _status(t)
                parts = [f"完成 {when}"]
                if reb:
                    parts = [f"完成 {day_of(t['date_closed'])} {when} → 归 {reb} · 次日补勾"]
                if st and st.lower() != "complete":
                    parts.append(st)
                lines.append(f"- {_name(t)}（{' · '.join(parts)}）")
            lines.append("")
        else:
            lines += ["**当日完成 0 条**（ClickUp 侧无记录）", ""]

        if g["open"]:
            lines += [f"**当日到期未完成 {len(g['open'])} 条（仅供参考，不是完成证据）**", ""]
            for t in g["open"]:
                lines.append(f"- {_name(t)}（状态 {_status(t) or '未知'}）")
            lines += [""]

        _section("进行中", g.get("in_progress") or [], note="便于写明日 Top 3")
        _section("逾期", g.get("overdue") or [], note="due 早于当日且未关")
        _section("跨天未闭合", g.get("cross_day") or [], note="创建日早于当日仍未关")

    if with_fillin:
        lines += [render_fillin(fillin, day), ""]

    lines += [
        "---",
        "",
        "以上为 ClickUp 侧证据，撰写复盘时按需取用；**四维分与熔断仍由复盘流程决定**。",
        "复盘 md 只收补剂 / 护肤的打卡勾选，ClickUp 习惯**不进**「一、日常打卡」。",
        "",
    ]
    return "\n".join(lines)


def render_habits_section(habits: list[dict], day: str) -> str:
    """渲染「行为习惯」段（含未完成）；不使用 ``- [x]`` 勾选语法。"""
    lines = [
        "## 行为习惯（habit_logs 候选）",
        "",
        f"> 目标日 **{day}** · 含未完成 · 与补剂/护肤打卡分栏（R3）。",
        "",
    ]
    if not habits:
        lines += ["> （无匹配到 config.HABITS 的任务）", ""]
        return "\n".join(lines)
    lines += ["| habit_key | 展示名 | 任务名 | 状态 |",
              "|-----------|--------|--------|------|"]
    for h in habits:
        st = "已完成" if h["done"] else (h["status"] or "未完成")
        lines.append(
            f"| {h['habit_key']} | {h['label']} | {h['name']} | {st} |"
        )
    lines.append("")
    return "\n".join(lines)


# ----------------------------------------------------------------------- CLI
USAGE = ("clickup [YYYY-MM-DD] [--out DIR] [--stdout] [--list ID]... "
         "[--with-habits] [--no-fillin]")


def _parse(argv: list[str]) -> tuple[str, str, bool, list[str], bool, bool]:
    """返回 ``(day, out_dir, to_stdout, list_ids, with_habits, with_fillin)``；非法参数抛 ValueError。

    v1.108.0 起填充卡默认随命令拉；``--no-fillin`` 显式关闭（离线 / 无该 list）。
    """
    day, out_dir, to_stdout = "", INBOX_DIR, False
    list_ids: list[str] = []
    with_habits = False
    with_fillin = True
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--stdout":
            to_stdout = True
        elif a == "--with-habits":
            with_habits = True
        elif a == "--no-fillin":
            with_fillin = False
        elif a == "--out" or a.startswith("--out="):
            if a.startswith("--out="):
                out_dir = a.split("=", 1)[1]
            else:
                i += 1
                if i >= len(argv):
                    raise ValueError("--out 需要跟一个目录")
                out_dir = argv[i]
        elif a == "--list" or a.startswith("--list="):
            if a.startswith("--list="):
                raw = a.split("=", 1)[1]
            else:
                i += 1
                if i >= len(argv):
                    raise ValueError("--list 需要跟一个 list id")
                raw = argv[i]
            list_ids += [p.strip() for p in raw.split(",") if p.strip()]
        elif a.startswith("-"):
            raise ValueError(f"未知参数: {a}")
        else:
            if day:
                raise ValueError(f"多余的参数: {a}（日期只接受一个）")
            day = a
        i += 1

    if day:
        try:
            datetime.date.fromisoformat(day)
        except ValueError:
            raise ValueError(f"日期格式应为 YYYY-MM-DD，收到: {day}") from None
    else:
        day = datetime.date.today().isoformat()
    return day, out_dir, to_stdout, list_ids, with_habits, with_fillin


def main(argv: list[str] | None = None, *, fetch=None, env=None, now=None) -> int:
    """CLI 入口。``fetch`` / ``env`` / ``now`` 可注入（测试离线跑）。"""
    argv = list(sys.argv[1:]) if argv is None else list(argv)

    if any(a in ("-h", "--help") for a in argv):
        print(f"用法: python -m review_tool {USAGE}")
        return 0

    try:
        require_enabled("clickup")
    except IntegrationDisabled as e:
        print(str(e), file=sys.stderr)
        return 2

    try:
        day, out_dir, to_stdout, list_ids, with_habits, with_fillin = _parse(argv)
    except ValueError as e:
        print(f"参数错误: {e}", file=sys.stderr)
        print(f"用法: python -m review_tool {USAGE}", file=sys.stderr)
        return 2

    try:
        key, team = load_creds(env=env)
    except CredError as e:
        print(f"凭据错误: {e}", file=sys.stderr)
        return 2

    try:
        groups = collect(day, list_ids or None, key=key, fetch=fetch)
        habit_tasks: list[dict] = []
        habits_view: list[dict] = []
        fillin: dict | None = None
        if with_habits:
            habit_tasks = fetch_tasks(HABITS_LIST_ID, key, fetch=fetch)
            habits_view = select_habits(habit_tasks)
        # 填充卡只在默认采集范围时拉（显式 --list 时尊重用户指定范围）；
        # 未配置 LIST_FILLIN = 关闭，不报错（开源 / 换机场景）。
        if with_fillin and not list_ids and LIST_FILLIN:
            try:
                fillin = parse_fillin(
                    fetch_tasks(LIST_FILLIN, key, fetch=fetch), day)
            except (urllib.error.HTTPError, urllib.error.URLError):
                # 填充卡取数失败不阻断行为素材（它是主观填报，非证据）
                fillin = None
    except urllib.error.HTTPError as e:
        code = getattr(e, "code", "?")
        hint = "（401/403 = token 失效或权限不足）" if str(code) in ("401", "403") else ""
        print(f"取数失败: HTTP {code} {hint}", file=sys.stderr)
        return 1
    except urllib.error.URLError as e:
        print(f"取数失败: 网络不可达 —— {e.reason}", file=sys.stderr)
        return 1

    stamp = now() if callable(now) else datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    text = render(day, groups, generated_at=stamp, workspace=team,
                  fillin=fillin, with_fillin=with_fillin)
    if with_habits:
        text = text.rstrip() + "\n\n" + render_habits_section(habits_view, day)
        # 延迟导入，避免 clickup ↔ habit_sync 循环
        from ..config import DB_PATH
        from ..storage.db import init_db
        from .habit_sync import sync_habits
        conn = init_db(DB_PATH)
        try:
            summary = sync_habits(conn, day, tasks=habit_tasks)
            print(f"habit_logs 已同步 {day}："
                  f"匹配 {summary['matched']} 项 / 写入 {summary['written']} 行")
        finally:
            conn.close()

    total = sum(len(g["done"]) for g in groups)
    if to_stdout:
        print(text)
        return 0

    os.makedirs(out_dir, exist_ok=True)
    out = os.path.join(out_dir, f"{CLICKUP_INBOX_PREFIX}-{day}.md")
    with open(out, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    print(f"已生成: {out}")
    print(f"当日完成合计 {total} 条；这是**素材**，不是复盘成品 —— "
          "按 skill daily-review-intake 转成复盘。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

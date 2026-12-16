"""AI 辅助月考出题与周检草稿（LP-N4）。

CLI 由 ``reports.path`` 的 ``quiz`` / ``review-draft`` 子命令挂接。

笔记筛选（月考）
----------------
范围单元 = curriculum 中已勾选（``done``）的单元。
笔记目录 = ``{path.dir}/笔记/*.md``（跳过模板名）。
纳入条件（满足任一且对应已完成单元或无法排除时收录）：

1. front-matter ``date: YYYY-MM-DD`` 落在目标月；优先于 mtime；
2. 文件名含单元 id（如 ``M01-U01`` / ``U01``）且该单元已完成；
3. 无 front-matter 日期时，用文件 mtime 的年月落在目标月，
   且文件名能匹配到至少一个已完成单元 id（避免无关摘录）。

若当月无匹配笔记，仍可生成骨架（题目留空 / TODO），并在结果中注明。

双模式
------
- ``workbuddy``：输出结构化素材包供宿主 AI；``--apply`` 写本地草稿，不调第三方。
- ``deepseek`` / openai 兼容：复用 L1 ``RedactingProvider``；外发前必脱敏。
  ``--preview`` 零写盘并打印脱敏 payload；``--apply`` 外发须另加 ``--yes-send``，
  否则 ``PayloadRejected``（CLI 无交互确认时的安全默认）。
"""
from __future__ import annotations

import calendar
import datetime as _dt
import os
import re
from typing import Any

from ..core.ai_draft import LLM_PENDING_HTML, stamp_llm_pending
from ..core.curriculum import next_units, pace
from ..core.llm_mode import LLM_MODE_DEEPSEEK, LLM_MODE_WORKBUDDY, normalize_llm_mode
from ..core.privacy_redact import default_redact_rules, redact
from ..integrations.llm.base import LLMRequest
from ..integrations.llm.factory import (
    PayloadRejected,
    ProviderConfig,
    RedactingProvider,
    build_provider,
)
from ..pipeline.paths import load_path

NOTES_DIRNAME = "笔记"
EXAM_DIRNAME = "检验"
WEEKLY_FILENAME = "周检.md"
NOTE_TEMPLATE_NAMES = frozenset({"单元笔记模板.md"})
PENDING_VISIBLE = "> 待人审 · AI 草稿"

_FM_DATE_RE = re.compile(
    r"^---\s*\n.*?^date\s*:\s*(\d{4}-\d{2}-\d{2})\s*$",
    re.M | re.S,
)
_CONFUSED_RE = re.compile(
    r"^##\s*没搞懂的\s*$\n(.*?)(?=^##\s|\Z)",
    re.M | re.S,
)
_UNIT_TOKEN_RE = re.compile(r"\b([A-Za-z]?\d+[A-Za-z0-9]*)\b")

QUIZ_SYSTEM = """你是 DailyLumen 学习路径助教。根据给定「已完成单元笔记摘录」出 10 道月考题。
硬规则：
1. 结构必须是：概念辨析 4 题、应用分析 4 题、跨模块 1 题、开放论述 1 题。
2. 只依据摘录中出现的概念与例子；⛔ 不得编造未出现的专有名词或个人隐私。
3. 输出 Markdown，标题为「# YYYY-MM 月考」，含「## 题目与作答」四分节；题号 1–10。
4. 每题一行题干即可，勿给标准答案；评分区留空。
5. 不要输出与题目无关的寒暄。
"""

REVIEW_SYSTEM = """你是 DailyLumen 学习路径助教。根据本周进度与笔记「没搞懂的」写一段周检草稿。
硬规则：
1. 输出一个「## YYYY-MM-DD 周检」段（日期用给定锚点日），只增不改风格。
2. 字段：本周完成、实际时长、节奏（正常/略慢/偏慢/暂停中 + ratio）、调整、下周 1–3 课。
3. ⛔ 不写「落后/警告」；只使用中性文案。
4. 只依据给定材料；不懂处照实列出，勿编造。
"""


def _read_text(path: str) -> str:
    with open(path, encoding="utf-8") as f:
        return f.read()


def _write_text(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "wb") as f:
        f.write(text.replace("\r\n", "\n").encode("utf-8"))


def _month_bounds(month: str) -> tuple[_dt.date, _dt.date]:
    y, m = month.split("-", 1)
    year, mon = int(y), int(m)
    if mon < 1 or mon > 12:
        raise ValueError(f"非法月份: {month}")
    last = calendar.monthrange(year, mon)[1]
    return _dt.date(year, mon, 1), _dt.date(year, mon, last)


def _parse_month(raw: str) -> str:
    text = (raw or "").strip()
    try:
        y, m = text.split("-", 1)
        year, mon = int(y), int(m)
        if mon < 1 or mon > 12:
            raise ValueError
        return f"{year:04d}-{mon:02d}"
    except (TypeError, ValueError):
        raise ValueError(f"月份格式应为 YYYY-MM，收到: {raw!r}") from None


def _week_bounds(as_of: _dt.date) -> tuple[_dt.date, _dt.date]:
    start = as_of - _dt.timedelta(days=as_of.weekday())
    end = start + _dt.timedelta(days=6)
    return start, end


def _done_units(curriculum: dict) -> list[dict]:
    out: list[dict] = []
    for m in curriculum.get("modules") or []:
        mid = m.get("id") or ""
        for u in m.get("units") or []:
            if not u.get("done"):
                continue
            out.append(
                {
                    "module_id": mid,
                    "id": u.get("id"),
                    "name": u.get("name"),
                    "hours": u.get("hours"),
                    "redo": bool(u.get("redo")),
                }
            )
    return out


def _note_front_date(text: str) -> _dt.date | None:
    m = _FM_DATE_RE.search(text or "")
    if not m:
        return None
    try:
        return _dt.date.fromisoformat(m.group(1))
    except ValueError:
        return None


def _mtime_date(path: str) -> _dt.date | None:
    try:
        ts = os.path.getmtime(path)
    except OSError:
        return None
    return _dt.datetime.fromtimestamp(ts).date()


def _unit_ids_in_name(name: str, done_ids: set[str]) -> list[str]:
    hits: list[str] = []
    upper_map = {i.upper(): i for i in done_ids}
    for tok in _UNIT_TOKEN_RE.findall(name or ""):
        key = tok.upper()
        if key in upper_map and upper_map[key] not in hits:
            hits.append(upper_map[key])
    # also try MODULE-UNIT compound stripped
    for did in done_ids:
        if did and did in name and did not in hits:
            hits.append(did)
    return hits


def collect_month_notes(
    path_dir: str,
    curriculum: dict,
    month: str,
) -> list[dict]:
    """收集目标月内与已完成单元相关的笔记摘录。

    见模块 docstring 的筛选规则。返回
    ``[{path, name, unit_ids, date, excerpt, confused}]``。
    """
    month = _parse_month(month)
    start, end = _month_bounds(month)
    done = _done_units(curriculum)
    done_ids = {str(u.get("id") or "") for u in done if u.get("id")}
    notes_dir = os.path.join(path_dir, NOTES_DIRNAME)
    if not os.path.isdir(notes_dir):
        return []
    out: list[dict] = []
    try:
        names = sorted(os.listdir(notes_dir))
    except OSError:
        return []
    for name in names:
        if not name.endswith(".md") or name in NOTE_TEMPLATE_NAMES:
            continue
        fpath = os.path.join(notes_dir, name)
        if not os.path.isfile(fpath):
            continue
        try:
            text = _read_text(fpath)
        except OSError:
            continue
        fm_date = _note_front_date(text)
        mtime = _mtime_date(fpath)
        unit_hits = _unit_ids_in_name(name, done_ids)
        in_month = False
        used_date: _dt.date | None = None
        if fm_date is not None:
            in_month = start <= fm_date <= end
            used_date = fm_date
        elif unit_hits and mtime is not None and start <= mtime <= end:
            in_month = True
            used_date = mtime
        elif unit_hits and fm_date is None and mtime is None:
            # 无日期信息但文件名明确指向已完成单元 → 仍纳入（保守收录）
            in_month = True
        if not in_month:
            continue
        if not unit_hits and not done_ids:
            continue
        if not unit_hits:
            # 有月份命中但文件名无单元 id：仅当笔记很少且全部 done 时跳过杂项
            continue
        excerpt = text.strip()
        if len(excerpt) > 4000:
            excerpt = excerpt[:4000] + "\n…(截断)"
        confused = extract_confused(text)
        out.append(
            {
                "path": fpath,
                "name": name,
                "unit_ids": unit_hits,
                "date": used_date.isoformat() if used_date else None,
                "excerpt": excerpt,
                "confused": confused,
            }
        )
    return out


def extract_confused(text: str) -> str:
    """抽取笔记 ``## 没搞懂的`` 段正文（可空）。"""
    m = _CONFUSED_RE.search((text or "").replace("\r\n", "\n"))
    if not m:
        return ""
    body = (m.group(1) or "").strip()
    # 去掉占位 "-" 空列表
    lines = [ln for ln in body.splitlines() if ln.strip() and ln.strip() != "-"]
    return "\n".join(lines).strip()


def collect_week_confused(
    path_dir: str,
    *,
    week_start: _dt.date,
    week_end: _dt.date,
) -> list[dict]:
    """本周有改动/日期的笔记中「没搞懂的」条目。"""
    notes_dir = os.path.join(path_dir, NOTES_DIRNAME)
    if not os.path.isdir(notes_dir):
        return []
    out: list[dict] = []
    try:
        names = sorted(os.listdir(notes_dir))
    except OSError:
        return []
    for name in names:
        if not name.endswith(".md") or name in NOTE_TEMPLATE_NAMES:
            continue
        fpath = os.path.join(notes_dir, name)
        if not os.path.isfile(fpath):
            continue
        try:
            text = _read_text(fpath)
        except OSError:
            continue
        fm_date = _note_front_date(text)
        mtime = _mtime_date(fpath)
        hit = False
        if fm_date is not None and week_start <= fm_date <= week_end:
            hit = True
        elif mtime is not None and week_start <= mtime <= week_end:
            hit = True
        if not hit:
            continue
        confused = extract_confused(text)
        if not confused:
            continue
        out.append({"name": name, "path": fpath, "confused": confused})
    return out


def build_quiz_material_pack(
    *,
    key: str,
    label: str,
    month: str,
    done_units: list[dict],
    notes: list[dict],
) -> str:
    """workbuddy 宿主素材包（Markdown）。"""
    lines = [
        f"# 月考出题素材包 · {label} [{key}] · {month}",
        "",
        "> 供宿主 AI 出题；仓库不调第三方。生成后写入"
        f" `检验/{month}-月考.md`，须带待人审头，已存在不覆盖。",
        "",
        "## 出题约束",
        "",
        "- 10 题：4 概念辨析 + 4 应用分析 + 1 跨模块 + 1 开放论述",
        "- 范围 = 下列已完成单元 + 笔记摘录",
        "- 勿编造摘录未出现的概念；勿外发未脱敏隐私",
        "",
        "## 已完成单元",
        "",
    ]
    if not done_units:
        lines.append("（本月范围内无已勾选单元）")
    else:
        for u in done_units:
            redo = " ⟲" if u.get("redo") else ""
            lines.append(
                f"- {u.get('module_id')}-{u.get('id')} {u.get('name')}{redo}"
            )
    lines.extend(["", "## 笔记摘录", ""])
    if not notes:
        lines.append("（无匹配笔记；可出骨架题干留空）")
    else:
        for n in notes:
            units = ",".join(n.get("unit_ids") or []) or "—"
            lines.append(f"### {n.get('name')} · units={units} · date={n.get('date') or '—'}")
            lines.append("")
            for ln in (n.get("excerpt") or "").splitlines():
                lines.append(f"> {ln}" if ln else ">")
            lines.append("")
    lines.extend(
        [
            "## 宿主任务",
            "",
            "1. 按约束填写 10 题；",
            "2. 人审后去掉待人审标记再作答；",
            "3. 薄弱单元回写 `02-课程体系.md` 标 ⟲。",
            "",
        ]
    )
    return "\n".join(lines)


def build_review_material_pack(
    *,
    key: str,
    label: str,
    as_of: str,
    progress: dict,
    pace_info: dict,
    week_actual_h: float | None,
    weekly_hours: float | None,
    next_list: list[dict],
    confused: list[dict],
) -> str:
    lines = [
        f"# 周检草稿素材包 · {label} [{key}] · as_of {as_of}",
        "",
        "> 供宿主 AI 起草周检段；`--apply` 后**追加**到 `周检.md`（只增不改）。",
        "",
        "## 进度与节奏",
        "",
        f"- 进度：{progress.get('units_done')}/{progress.get('units_total')} "
        f"({progress.get('pct')}%, 主干 {progress.get('core_pct')}%)",
        f"- 节奏：{pace_info.get('label')} · ratio≈{pace_info.get('ratio')}",
        f"- 本周实际：{week_actual_h if week_actual_h is not None else '—'}h / "
        f"计划 {weekly_hours if weekly_hours is not None else '—'}h",
        "",
        "## 下周候选",
        "",
    ]
    if not next_list:
        lines.append("（暂无未完成单元）")
    else:
        for u in next_list:
            redo = " ⟲" if u.get("redo") else ""
            lines.append(f"- {u.get('module_id')}-{u.get('id')} {u.get('name')}{redo}")
    lines.extend(["", "## 没搞懂的", ""])
    if not confused:
        lines.append("（本周笔记无「没搞懂的」非空条目）")
    else:
        for c in confused:
            lines.append(f"### {c.get('name')}")
            lines.append("")
            for ln in (c.get("confused") or "").splitlines():
                lines.append(f"> {ln}" if ln else ">")
            lines.append("")
    lines.extend(
        [
            "## 宿主任务",
            "",
            f"输出一段 `## {as_of} 周检`，字段：本周完成 / 实际时长 / 节奏 / 调整 / 下周 1–3 课。",
            "中性文案；勿写落后/警告。",
            "",
        ]
    )
    return "\n".join(lines)


def render_quiz_skeleton(
    *,
    month: str,
    key: str,
    label: str,
    done_units: list[dict],
    mode: str,
    body: str | None = None,
) -> str:
    """月考草稿全文（含待人审头）。``body`` 为模型填题段时可替换「题目与作答」。"""
    scope = (
        ", ".join(
            f"{u.get('module_id')}-{u.get('id')}" for u in done_units
        )
        or "（无）"
    )
    header = [
        LLM_PENDING_HTML,
        f"# {month} 月考",
        "",
        PENDING_VISIBLE,
        f"> 模式={mode} · 路径={label} [{key}] · 范围单元见下 · 人审后方可作答定稿。",
        "",
        "## 元信息",
        "",
        f"- 路径：{label} [{key}]",
        f"- 范围单元：{scope}",
        "- 作答日：",
        "",
    ]
    if body and body.strip():
        content = body.strip()
        if not content.startswith("#"):
            content = (
                "## 题目与作答\n\n" + content
            )
        # 确保评分区存在
        if "## 评分与薄弱点" not in content:
            content += (
                "\n\n## 评分与薄弱点\n\n"
                "- 总分 / 自评：\n"
                "- 薄弱单元（在 `02-课程体系.md` 标 `⟲`）：\n"
            )
        return "\n".join(header) + content.rstrip() + "\n"

    lines = header + [
        "## 题目与作答",
        "",
        "### 概念辨析（4）",
        "",
        "1. TODO",
        "2. TODO",
        "3. TODO",
        "4. TODO",
        "",
        "### 应用分析（4）",
        "",
        "5. TODO",
        "6. TODO",
        "7. TODO",
        "8. TODO",
        "",
        "### 跨模块（1）",
        "",
        "9. TODO",
        "",
        "### 开放论述（1）",
        "",
        "10. TODO",
        "",
        "## 评分与薄弱点",
        "",
        "- 总分 / 自评：",
        "- 薄弱单元（在 `02-课程体系.md` 标 `⟲`）：",
        "",
        "<!-- workbuddy: 请宿主根据素材包替换上方 TODO -->",
        "",
    ]
    return "\n".join(lines)


def render_review_section(
    *,
    as_of: str,
    progress: dict,
    pace_info: dict,
    week_actual_h: float | None,
    weekly_hours: float | None,
    next_list: list[dict],
    confused: list[dict],
    body: str | None = None,
) -> str:
    if body and body.strip():
        text = body.strip()
        if not text.startswith("#"):
            text = f"## {as_of} 周检\n\n" + text
        return text.rstrip() + "\n"

    nxt_lines = []
    for u in (next_list or [])[:3]:
        redo = " ⟲" if u.get("redo") else ""
        nxt_lines.append(f"  - {u.get('module_id')}-{u.get('id')} {u.get('name')}{redo}")
    if not nxt_lines:
        nxt_lines = ["  - （暂无）"]
    confused_bits = []
    for c in confused or []:
        confused_bits.append(f"{c.get('name')}: {c.get('confused')}")
    adjust = "；".join(confused_bits) if confused_bits else "维持"
    ratio = pace_info.get("ratio")
    ratio_s = f"{ratio}" if ratio is not None else "—"
    actual_s = f"{week_actual_h}h" if week_actual_h is not None else "—"
    plan_s = f"{weekly_hours}h" if weekly_hours is not None else "—"
    lines = [
        f"## {as_of} 周检",
        "",
        f"> {PENDING_VISIBLE.lstrip('> ').strip()}（AI 草稿，人审后可改）",
        "",
        f"- **本周完成**：进度 {progress.get('units_done')}/{progress.get('units_total')} "
        f"({progress.get('pct')}%)",
        f"- **实际时长**：{actual_s}（计划 {plan_s}；对照 tutor --paths / learning_logs）",
        f"- **节奏**：{pace_info.get('label') or '—'}（ratio ≈ {ratio_s}）",
        f"- **调整**：{adjust}",
        "- **下周 1–3 课**：",
        *nxt_lines,
        "",
    ]
    return "\n".join(lines)


def redact_preview_text(text: str) -> str:
    """对预览文本做默认脱敏（手机/邮箱/身份证 + 数值模糊）。"""
    return redact(text, default_redact_rules())


def _resolve_mode(explicit: str | None) -> str:
    if explicit:
        return normalize_llm_mode(explicit)
    try:
        from ..config import get_llm_mode

        return normalize_llm_mode(get_llm_mode())
    except Exception:
        return LLM_MODE_WORKBUDDY


def _provider_for_mode(
    mode: str,
    *,
    yes_send: bool,
    last_payload_holder: dict[str, str] | None = None,
    provider_override: Any | None = None,
) -> Any:
    if provider_override is not None:
        if isinstance(provider_override, RedactingProvider):
            return provider_override
        return RedactingProvider(
            provider_override,
            rules=default_redact_rules(),
            redact_enabled=True,
            confirm_payload=True,
            confirm_fn=(lambda _p: bool(yes_send)),
            last_payload_holder=last_payload_holder,
        )
    if mode == LLM_MODE_WORKBUDDY:
        return build_provider(
            ProviderConfig(provider="workbuddy", confirm_payload=False),
            last_payload_holder=last_payload_holder,
        )
    # deepseek
    from ..config import SETTINGS

    cfg = ProviderConfig(
        provider="deepseek",
        api_key=getattr(SETTINGS, "deepseek_api_key", "") or "",
        base_url=getattr(SETTINGS, "deepseek_base_url", "") or "",
        model=getattr(SETTINGS, "deepseek_model", "") or "",
        timeout_s=float(getattr(SETTINGS, "deepseek_timeout_s", 60) or 60),
        redact_enabled=True,
        confirm_payload=True,
    )
    return build_provider(
        cfg,
        confirm_fn=lambda _preview: bool(yes_send),
        last_payload_holder=last_payload_holder,
    )


def _quiz_user_prompt(month: str, pack: str) -> str:
    return (
        f"目标月：{month}\n\n"
        "请根据下列素材包出 10 道月考题（只输出月考 Markdown 正文）：\n\n"
        f"{pack}\n"
    )


def _review_user_prompt(as_of: str, pack: str) -> str:
    return (
        f"锚点日：{as_of}\n\n"
        "请根据下列素材包写一周检段（只输出该段 Markdown）：\n\n"
        f"{pack}\n"
    )


def run_quiz(
    key: str,
    *,
    month: str,
    preview: bool = True,
    apply: bool = False,
    yes_send: bool = False,
    mode: str | None = None,
    root: str | None = None,
    provider: Any | None = None,
) -> dict:
    """生成月考草稿。默认 preview（零写盘）。"""
    month = _parse_month(month)
    if apply and preview:
        # apply 优先；CLI 应互斥，这里容错
        preview = False
    if not apply and not preview:
        preview = True

    item = load_path(key, root=root)
    if item is None:
        return {"ok": False, "error": "not_found", "key": key, "written": False}

    cur = item.get("curriculum") or {}
    meta = item.get("meta") or {}
    label = meta.get("label") or item.get("key") or key
    path_dir = item.get("dir") or ""
    done = _done_units(cur)
    notes = collect_month_notes(path_dir, cur, month)
    resolved = _resolve_mode(mode)
    pack = build_quiz_material_pack(
        key=item.get("key") or key,
        label=label,
        month=month,
        done_units=done,
        notes=notes,
    )
    redacted_pack = redact_preview_text(pack)
    dest = os.path.join(path_dir, EXAM_DIRNAME, f"{month}-月考.md")
    exists = os.path.isfile(dest)

    result: dict[str, Any] = {
        "ok": True,
        "key": item.get("key") or key,
        "label": label,
        "month": month,
        "mode": resolved,
        "preview": preview,
        "apply": apply,
        "dest": dest,
        "exists": exists,
        "notes": len(notes),
        "done_units": len(done),
        "written": False,
        "redacted_payload": redacted_pack,
        "material_pack": pack if resolved == LLM_MODE_WORKBUDDY else None,
    }

    if preview:
        result["draft"] = render_quiz_skeleton(
            month=month,
            key=result["key"],
            label=label,
            done_units=done,
            mode=resolved,
        )
        return result

    # apply
    if exists:
        result["ok"] = False
        result["error"] = "exists"
        result["message"] = f"已存在，拒绝覆盖: {dest}"
        return result

    body: str | None = None
    if resolved == LLM_MODE_DEEPSEEK:
        holder: dict[str, str] = {}
        try:
            prov = _provider_for_mode(
                resolved,
                yes_send=yes_send,
                last_payload_holder=holder,
                provider_override=provider,
            )
            user = _quiz_user_prompt(month, pack)
            # 预存脱敏预览（即使拒绝也能从 holder 读）
            req = LLMRequest(
                messages=(
                    {"role": "system", "content": QUIZ_SYSTEM},
                    {"role": "user", "content": user},
                )
            )
            resp = prov.complete(req)
            body = (resp.text or "").strip() or None
            result["redacted_payload"] = holder.get("text") or redact_preview_text(
                f"system: {QUIZ_SYSTEM}\nuser: {user}"
            )
        except PayloadRejected:
            result["ok"] = False
            result["error"] = "payload_rejected"
            result["message"] = (
                "deepseek 外发被拒绝：请先 --preview 审看脱敏 payload，"
                "确认后使用 --apply --yes-send"
            )
            result["redacted_payload"] = holder.get("text") or result["redacted_payload"]
            return result
        except Exception as e:
            result["ok"] = False
            result["error"] = "llm_error"
            result["message"] = str(e)
            return result

    draft = render_quiz_skeleton(
        month=month,
        key=result["key"],
        label=label,
        done_units=done,
        mode=resolved,
        body=body,
    )
    # workbuddy：把素材包附在文末，方便宿主
    if resolved == LLM_MODE_WORKBUDDY:
        draft = draft.rstrip() + "\n\n---\n\n" + pack + "\n"
        draft = stamp_llm_pending(draft)

    _write_text(dest, draft)
    result["written"] = True
    result["draft"] = draft
    return result


def run_review_draft(
    key: str,
    *,
    preview: bool = True,
    apply: bool = False,
    yes_send: bool = False,
    mode: str | None = None,
    root: str | None = None,
    as_of: str | None = None,
    week_actual_h: float | None = None,
    provider: Any | None = None,
) -> dict:
    """生成周检草稿段。``--apply`` 追加到 ``周检.md``。"""
    if apply and preview:
        preview = False
    if not apply and not preview:
        preview = True

    item = load_path(key, root=root)
    if item is None:
        return {"ok": False, "error": "not_found", "key": key, "written": False}

    day = _dt.date.fromisoformat(as_of) if as_of else _dt.date.today()
    week_start, week_end = _week_bounds(day)
    cur = item.get("curriculum") or {}
    meta = item.get("meta") or {}
    label = meta.get("label") or item.get("key") or key
    path_dir = item.get("dir") or ""
    prog = item.get("progress") or {}
    # 无 learning_logs 时用 curriculum pace（actual 可由调用方注入）
    pace_info = pace(cur, day.isoformat(), actual_hours=week_actual_h)
    nxt = next_units(cur, n=3)
    confused = collect_week_confused(
        path_dir, week_start=week_start, week_end=week_end
    )
    resolved = _resolve_mode(mode)
    pack = build_review_material_pack(
        key=item.get("key") or key,
        label=label,
        as_of=day.isoformat(),
        progress=prog,
        pace_info=pace_info,
        week_actual_h=week_actual_h,
        weekly_hours=meta.get("weekly_hours"),
        next_list=nxt,
        confused=confused,
    )
    redacted_pack = redact_preview_text(pack)
    dest = os.path.join(path_dir, WEEKLY_FILENAME)

    result: dict[str, Any] = {
        "ok": True,
        "key": item.get("key") or key,
        "label": label,
        "as_of": day.isoformat(),
        "week_start": week_start.isoformat(),
        "week_end": week_end.isoformat(),
        "mode": resolved,
        "preview": preview,
        "apply": apply,
        "dest": dest,
        "confused": len(confused),
        "written": False,
        "redacted_payload": redacted_pack,
        "material_pack": pack if resolved == LLM_MODE_WORKBUDDY else None,
        "pace": pace_info,
    }

    section = render_review_section(
        as_of=day.isoformat(),
        progress=prog,
        pace_info=pace_info,
        week_actual_h=week_actual_h,
        weekly_hours=meta.get("weekly_hours"),
        next_list=nxt,
        confused=confused,
    )

    if preview:
        result["section"] = section
        return result

    body: str | None = None
    if resolved == LLM_MODE_DEEPSEEK:
        holder: dict[str, str] = {}
        try:
            prov = _provider_for_mode(
                resolved,
                yes_send=yes_send,
                last_payload_holder=holder,
                provider_override=provider,
            )
            user = _review_user_prompt(day.isoformat(), pack)
            req = LLMRequest(
                messages=(
                    {"role": "system", "content": REVIEW_SYSTEM},
                    {"role": "user", "content": user},
                )
            )
            resp = prov.complete(req)
            body = (resp.text or "").strip() or None
            result["redacted_payload"] = holder.get("text") or redact_preview_text(
                f"system: {REVIEW_SYSTEM}\nuser: {user}"
            )
        except PayloadRejected:
            result["ok"] = False
            result["error"] = "payload_rejected"
            result["message"] = (
                "deepseek 外发被拒绝：请先 --preview 审看脱敏 payload，"
                "确认后使用 --apply --yes-send"
            )
            result["redacted_payload"] = holder.get("text") or result["redacted_payload"]
            return result
        except Exception as e:
            result["ok"] = False
            result["error"] = "llm_error"
            result["message"] = str(e)
            return result
        section = render_review_section(
            as_of=day.isoformat(),
            progress=prog,
            pace_info=pace_info,
            week_actual_h=week_actual_h,
            weekly_hours=meta.get("weekly_hours"),
            next_list=nxt,
            confused=confused,
            body=body,
        )

    result["section"] = section
    # append only
    existing = ""
    if os.path.isfile(dest):
        try:
            existing = _read_text(dest)
        except OSError as e:
            result["ok"] = False
            result["error"] = "io_error"
            result["message"] = str(e)
            return result
    else:
        existing = "# 周检\n\n> 每周追加一段，**只增不改**。\n\n"

    # 幂等：同日标题已存在则拒绝重复追加
    heading = f"## {day.isoformat()} 周检"
    if heading in existing:
        result["ok"] = False
        result["error"] = "exists"
        result["message"] = f"周检已有 {heading}，拒绝重复追加"
        return result

    new_text = existing.rstrip() + "\n\n" + section.lstrip() + "\n"
    _write_text(dest, new_text)
    result["written"] = True
    return result


def render_quiz_result(data: dict) -> str:
    lines = [
        f"path quiz [{data.get('key')}] · {data.get('month')} · "
        f"{'preview' if data.get('preview') else 'apply'} · mode={data.get('mode')}"
    ]
    if data.get("error"):
        lines.append(f"error: {data.get('error')} · {data.get('message') or ''}")
    lines.append(
        f"notes={data.get('notes', 0)} done_units={data.get('done_units', 0)} "
        f"written={data.get('written')} exists={data.get('exists')}"
    )
    if data.get("dest"):
        lines.append(f"dest: {data.get('dest')}")
    payload = data.get("redacted_payload") or ""
    if data.get("preview") or data.get("error") == "payload_rejected":
        lines.append("—— 脱敏 payload 预览 ——")
        lines.append(payload if payload else "（空）")
    if data.get("preview") and data.get("draft"):
        lines.append("—— 草稿预览（未写盘） ——")
        lines.append(str(data.get("draft")))
    elif data.get("material_pack") and data.get("mode") == LLM_MODE_WORKBUDDY and data.get("preview"):
        lines.append("—— workbuddy 素材包 ——")
        lines.append(str(data.get("material_pack")))
    return "\n".join(lines)


def render_review_result(data: dict) -> str:
    lines = [
        f"path review-draft [{data.get('key')}] · as_of {data.get('as_of')} · "
        f"{'preview' if data.get('preview') else 'apply'} · mode={data.get('mode')}"
    ]
    if data.get("error"):
        lines.append(f"error: {data.get('error')} · {data.get('message') or ''}")
    lines.append(
        f"confused={data.get('confused', 0)} written={data.get('written')} "
        f"week={data.get('week_start')}→{data.get('week_end')}"
    )
    if data.get("dest"):
        lines.append(f"dest: {data.get('dest')}")
    payload = data.get("redacted_payload") or ""
    if data.get("preview") or data.get("error") == "payload_rejected":
        lines.append("—— 脱敏 payload 预览 ——")
        lines.append(payload if payload else "（空）")
    if data.get("section"):
        lines.append("—— 周检段 ——")
        lines.append(str(data.get("section")))
    return "\n".join(lines)


__all__ = [
    "PENDING_VISIBLE",
    "build_quiz_material_pack",
    "build_review_material_pack",
    "collect_month_notes",
    "collect_week_confused",
    "extract_confused",
    "redact_preview_text",
    "render_quiz_result",
    "render_quiz_skeleton",
    "render_review_result",
    "render_review_section",
    "run_quiz",
    "run_review_draft",
]

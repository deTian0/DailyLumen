"""学习路径课程体系纯规则：解析 ``02-课程体系.md``、进度、下一课、节奏。

零 I/O：禁止 os / pathlib / sqlite3 / shutil / subprocess / glob。
``as_of`` 必须由调用方显式传入。坏输入永不抛异常——缺字段取缺省，
错行进 ``warnings``（含行号与原因）。

语法见 ``docs/设计说明.md``「学习路径（LP）」与计划文档 §2。
"""
from __future__ import annotations

import re
from datetime import datetime

_FULLWIDTH = str.maketrans("０１２３４５６７８９", "0123456789")

_FM_BOUNDARY = re.compile(r"^---\s*$", re.M)
_MODULE_RE = re.compile(
    r"^##\s*(?P<id>[A-Za-z]?\d+[A-Za-z0-9]*)\s+"
    r"(?P<name>.+?)$"
)
_UNIT_RE = re.compile(
    r"^\s*[-*]\s*\[(?P<mark>[xX ])\]\s*"
    r"(?P<id>[A-Za-z]?\d+[A-Za-z0-9]*)\s+"
    r"(?P<rest>.+?)$"
)
_DURATION_RE = re.compile(
    r"(?:(?P<h>\d+(?:\.\d+)?)\s*(?:h|H|小时|時))?"
    r"(?:(?P<m>\d+(?:\.\d+)?)\s*(?:min|m|M|分钟|分))?"
)
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

_STATUS_DONE = frozenset({"done", "completed", "finished"})
_STATUS_DROPPED = frozenset({"dropped", "abandoned"})
_STATUS_PAUSED = frozenset({"paused", "pause", "on_hold"})


def _norm_sep(s: str) -> str:
    return (
        (s or "")
        .replace("｜", "|")
        .replace("：", ":")
        .translate(_FULLWIDTH)
    )


def _parse_date(s: str | None) -> datetime | None:
    if not s:
        return None
    text = str(s).strip()
    if not _DATE_RE.match(text):
        return None
    try:
        return datetime.strptime(text, "%Y-%m-%d")
    except ValueError:
        return None


def _parse_hours(raw: str | None) -> float | None:
    if raw is None:
        return None
    text = _norm_sep(str(raw)).strip().lower()
    if not text:
        return None
    # bare number → hours
    if re.fullmatch(r"\d+(?:\.\d+)?", text):
        return float(text)
    m = _DURATION_RE.fullmatch(text.replace(" ", ""))
    if not m:
        # try extract first number as hours
        n = re.search(r"\d+(?:\.\d+)?", text)
        return float(n.group()) if n else None
    h = float(m.group("h") or 0)
    mi = float(m.group("m") or 0)
    if h == 0 and mi == 0:
        return None
    return h + mi / 60.0


def _parse_aliases(raw: str) -> list[str]:
    text = (raw or "").strip()
    if not text:
        return []
    if text.startswith("[") and text.endswith("]"):
        text = text[1:-1]
    parts = re.split(r"[,，]", text)
    return [p.strip().strip("'\"") for p in parts if p.strip().strip("'")]


def _parse_front_matter(block: str) -> tuple[dict, list[dict]]:
    meta: dict = {
        "path": "",
        "label": "",
        "aliases": [],
        "status": "active",
        "start": "",
        "target_end": "",
        "weekly_hours": None,
    }
    warnings: list[dict] = []
    for i, raw in enumerate(block.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if ":" not in line and "：" not in line:
            warnings.append({"line": i, "reason": f"front matter 无法解析: {line}"})
            continue
        # partition-compatible: prefer ASCII colon, then fullwidth
        if ":" in line:
            key, _, val = line.partition(":")
        else:
            key, _, val = line.partition("：")
        key = key.strip().lower()
        val = val.strip()
        if key in ("path", "key"):
            meta["path"] = val
        elif key == "label":
            meta["label"] = val
        elif key == "aliases":
            meta["aliases"] = _parse_aliases(val)
        elif key == "status":
            meta["status"] = (val or "active").strip().lower() or "active"
        elif key == "start":
            meta["start"] = val
        elif key in ("target_end", "end", "target"):
            meta["target_end"] = val
        elif key in ("weekly_hours", "weekly_h", "hours_per_week"):
            try:
                meta["weekly_hours"] = float(val) if val else None
            except ValueError:
                warnings.append({"line": i, "reason": f"weekly_hours 非数值: {val}"})
                meta["weekly_hours"] = None
        else:
            meta[key] = val
    return meta, warnings


def _split_module_parts(title: str) -> tuple[list[str], bool]:
    """从模块标题残余解析先修与选修标记。"""
    text = _norm_sep(title)
    elective = False
    prereqs: list[str] = []
    for part in text.split("|"):
        p = part.strip()
        if not p:
            continue
        low = p.lower()
        if p == "选修" or low == "elective":
            elective = True
            continue
        if p.startswith("先修") or low.startswith("prereq"):
            _, _, rest = p.partition(":")
            rest = rest.strip()
            if not rest or rest in ("无", "none", "-", "—"):
                prereqs = []
            else:
                prereqs = [x.strip() for x in re.split(r"[,，、\s]+", rest) if x.strip()]
            continue
    return prereqs, elective


def _parse_unit_rest(rest: str) -> tuple[str, float | None, str | None, bool]:
    text = _norm_sep(rest).strip()
    redo = False
    if "⟲" in text or "↻" in text or text.endswith("[redo]"):
        redo = True
        text = text.replace("⟲", "").replace("↻", "").replace("[redo]", "").strip()
    parts = [p.strip() for p in text.split("|")]
    name = parts[0] if parts else ""
    hours: float | None = None
    material: str | None = None
    if len(parts) >= 2:
        hours = _parse_hours(parts[1])
        if hours is None:
            material = parts[1] or None
    if len(parts) >= 3:
        material = parts[2] or None
    return name, hours, material, redo


def parse_curriculum(text: str) -> dict:
    """解析课程体系 md → ``{meta, modules, warnings}``。永不抛异常。"""
    warnings: list[dict] = []
    src = text or ""
    meta: dict = {
        "path": "",
        "label": "",
        "aliases": [],
        "status": "active",
        "start": "",
        "target_end": "",
        "weekly_hours": None,
    }
    body = src
    lines = src.splitlines()
    # front matter: first --- ... ---
    if lines and lines[0].strip() == "---":
        end = None
        for i in range(1, len(lines)):
            if lines[i].strip() == "---":
                end = i
                break
        if end is not None:
            fm_block = "\n".join(lines[1:end])
            meta, fm_warn = _parse_front_matter(fm_block)
            # remap fm warning lines to absolute ( +1 for opening ---)
            for w in fm_warn:
                warnings.append({"line": int(w["line"]) + 1, "reason": w["reason"]})
            body = "\n".join(lines[end + 1 :])
            body_line_offset = end + 1
        else:
            warnings.append({"line": 1, "reason": "front matter 缺少结束 ---"})
            body_line_offset = 0
    else:
        body_line_offset = 0

    modules: list[dict] = []
    current: dict | None = None
    body_lines = body.splitlines()
    for idx, raw in enumerate(body_lines):
        line_no = body_line_offset + idx + 1
        stripped = raw.strip()
        if not stripped:
            continue
        if stripped.startswith(">") or stripped.startswith("<!--"):
            continue

        if stripped.startswith("##"):
            m = _MODULE_RE.match(stripped)
            if not m:
                warnings.append({"line": line_no, "reason": f"模块行无法解析: {stripped}"})
                current = None
                continue
            mid = m.group("id")
            name_and_rest = m.group("name").strip()
            # name is before first ｜/| that starts 先修/选修; keep human name
            norm = _norm_sep(name_and_rest)
            name_part = norm.split("|", 1)[0].strip()
            prereqs, elective = _split_module_parts(name_and_rest)
            current = {
                "id": mid,
                "name": name_part,
                "prereqs": prereqs,
                "elective": elective,
                "units": [],
                "line": line_no,
            }
            modules.append(current)
            continue

        um = _UNIT_RE.match(raw)
        if um:
            if current is None:
                warnings.append({"line": line_no, "reason": "单元行出现在模块外"})
                continue
            name, hours, material, redo = _parse_unit_rest(um.group("rest"))
            current["units"].append(
                {
                    "id": um.group("id"),
                    "name": name,
                    "hours": hours,
                    "material": material,
                    "done": um.group("mark").lower() == "x",
                    "redo": redo,
                    "line": line_no,
                }
            )
            continue

        # ignore other headings / prose; flag only list-like leftovers
        if stripped.startswith(("-", "*")) and "[" in stripped:
            warnings.append({"line": line_no, "reason": f"单元行无法解析: {stripped}"})

    return {"meta": meta, "modules": modules, "warnings": warnings}


def progress(cur: dict) -> dict:
    """统计单元/时长进度；``core_*`` 排除选修模块。"""
    modules = (cur or {}).get("modules") or []
    units_done = units_total = 0
    core_done = core_total = 0
    hours_done = hours_total = 0.0
    core_hours_done = core_hours_total = 0.0
    for mod in modules:
        elective = bool(mod.get("elective"))
        for u in mod.get("units") or []:
            units_total += 1
            h = float(u["hours"]) if u.get("hours") is not None else 0.0
            hours_total += h
            if u.get("done"):
                units_done += 1
                hours_done += h
            if not elective:
                core_total += 1
                core_hours_total += h
                if u.get("done"):
                    core_done += 1
                    core_hours_done += h
    pct = round(100.0 * units_done / units_total, 1) if units_total else 0.0
    core_pct = round(100.0 * core_done / core_total, 1) if core_total else 0.0
    return {
        "units_done": units_done,
        "units_total": units_total,
        "hours_done": round(hours_done, 2),
        "hours_total": round(hours_total, 2),
        "pct": pct,
        "core_pct": core_pct,
        "core_done": core_done,
        "core_total": core_total,
        "core_hours_done": round(core_hours_done, 2),
        "core_hours_total": round(core_hours_total, 2),
    }


def _module_complete(mod: dict) -> bool:
    units = mod.get("units") or []
    if not units:
        return True
    return all(bool(u.get("done")) for u in units)


def _unlocked_module_ids(modules: list[dict]) -> set[str]:
    by_id = {m["id"]: m for m in modules if m.get("id")}
    unlocked: set[str] = set()
    changed = True
    while changed:
        changed = False
        for m in modules:
            mid = m.get("id")
            if not mid or mid in unlocked:
                continue
            prereqs = m.get("prereqs") or []
            ok = True
            for p in prereqs:
                if p not in by_id or not _module_complete(by_id[p]):
                    ok = False
                    break
            if ok:
                unlocked.add(mid)
                changed = True
    return unlocked


def next_units(cur: dict, n: int = 3) -> list[dict]:
    """先修已完成的模块中，按序取未完成单元；``redo`` 优先。"""
    modules = (cur or {}).get("modules") or []
    unlocked = _unlocked_module_ids(modules)
    redo_first: list[dict] = []
    normal: list[dict] = []
    for mod in modules:
        mid = mod.get("id")
        if mid not in unlocked:
            continue
        for u in mod.get("units") or []:
            if u.get("done"):
                continue
            item = {
                "module_id": mid,
                "module_name": mod.get("name") or mid,
                "elective": bool(mod.get("elective")),
                "id": u.get("id"),
                "name": u.get("name") or "",
                "hours": u.get("hours"),
                "material": u.get("material"),
                "done": False,
                "redo": bool(u.get("redo")),
                "line": u.get("line"),
            }
            if u.get("redo"):
                redo_first.append(item)
            else:
                normal.append(item)
    ordered = redo_first + normal
    limit = max(0, int(n))
    return ordered[:limit]


def expected_hours(
    meta: dict, as_of: str, hours_total: float | None = None
) -> float:
    """按 ``weekly_hours`` 与 ``start``→``as_of`` 的分数周估算应投入时长。"""
    meta = meta or {}
    weekly = meta.get("weekly_hours")
    try:
        weekly_f = float(weekly) if weekly is not None else 0.0
    except (TypeError, ValueError):
        weekly_f = 0.0
    if weekly_f <= 0:
        return 0.0
    start = _parse_date(meta.get("start"))
    as_of_d = _parse_date(as_of)
    if start is None or as_of_d is None:
        return 0.0
    if as_of_d < start:
        return 0.0
    weeks = (as_of_d - start).days / 7.0
    expected = weekly_f * weeks
    if hours_total is not None:
        try:
            expected = min(expected, float(hours_total))
        except (TypeError, ValueError):
            pass
    return round(expected, 2)


def pace(
    cur: dict, as_of: str, actual_hours: float | None = None
) -> dict:
    """节奏：中性标签，不写落后/警告。"""
    cur = cur or {}
    meta = cur.get("meta") or {}
    status = str(meta.get("status") or "active").lower()
    prog = progress(cur)
    done_h = float(prog["hours_done"])
    expected_h = expected_hours(meta, as_of, hours_total=prog["hours_total"] or None)
    if actual_hours is None:
        actual_h = done_h
    else:
        try:
            actual_h = float(actual_hours)
        except (TypeError, ValueError):
            actual_h = done_h

    label = "正常"
    start = _parse_date(meta.get("start"))
    as_of_d = _parse_date(as_of)
    if status in _STATUS_DONE:
        label = "已完成"
    elif status in _STATUS_DROPPED:
        label = "已放弃"
    elif status in _STATUS_PAUSED:
        label = "暂停中"
    elif start is not None and as_of_d is not None and as_of_d < start:
        label = "未开始"
    elif expected_h <= 0 and prog["units_done"] == 0:
        label = "未开始"
    elif expected_h <= 0:
        label = "正常"
    else:
        ratio_tmp = actual_h / expected_h
        if ratio_tmp >= 0.9:
            label = "正常"
        elif ratio_tmp >= 0.7:
            label = "略慢"
        else:
            label = "偏慢"

    ratio = None
    if expected_h > 0:
        ratio = round(actual_h / expected_h, 3)

    return {
        "expected_h": expected_h,
        "done_h": round(done_h, 2),
        "actual_h": round(actual_h, 2),
        "ratio": ratio,
        "label": label,
    }


def _split_nl(raw: str) -> tuple[str, str]:
    if raw.endswith("\r\n"):
        return raw[:-2], "\r\n"
    if raw.endswith("\n"):
        return raw[:-1], "\n"
    if raw.endswith("\r"):
        return raw[:-1], "\r"
    return raw, ""


def _apply_redo_marker(rest: str, *, want_redo: bool) -> str:
    """在单元 rest 上增删 ⟲/↻/[redo]，尽量不动其余字符。"""
    has = ("⟲" in rest) or ("↻" in rest) or ("[redo]" in rest.lower())
    if want_redo and has:
        return rest
    if not want_redo and not has:
        return rest
    if not want_redo:
        out = rest.replace("⟲", "").replace("↻", "")
        out = re.sub(r"\[redo\]", "", out, flags=re.I)
        # 去掉标记留下的多余尾随空白，但保留 rest 内部原有单空格结构
        out = re.sub(r"[ \t]+$", "", out)
        out = re.sub(r"[ \t]{2,}", " ", out)
        return out
    # want_redo and not has → 追加标准标记
    core = re.sub(r"[ \t]+$", "", rest)
    return f"{core} ⟲" if core else "⟲"


def toggle_unit_line(
    text: str,
    module_id: str,
    unit_id: str,
    *,
    done: bool | None = None,
    redo: bool | None = None,
) -> tuple[str, dict]:
    """仅替换指定模块下匹配单元的勾选 / ⟲；其余字节不变。零 I/O。

    ``done`` / ``redo`` 为 ``None`` 时保留原标记。找不到 → 原文 +
    ``{ok: False, error: "not_found", ...}``；找到则返回替换后文本与详情
    （含 ``changed``：结果行与原行相同则为 False）。
    """
    mid = str(module_id or "").strip()
    uid = str(unit_id or "").strip()
    src = text if text is not None else ""
    not_found = {
        "ok": False,
        "error": "not_found",
        "module_id": mid,
        "unit_id": uid,
    }
    if not mid or not uid:
        return src, not_found

    lines = src.splitlines(keepends=True)
    current: str | None = None
    for idx, raw in enumerate(lines):
        body, nl = _split_nl(raw)
        stripped = body.strip()
        if stripped.startswith("##"):
            m = _MODULE_RE.match(stripped)
            current = m.group("id") if m else None
            continue

        um = _UNIT_RE.match(body)
        if not um:
            continue
        if current != mid or um.group("id") != uid:
            continue

        mark = um.group("mark")
        was_done = mark.lower() == "x"
        rest = um.group("rest")
        _name, _hours, _material, was_redo = _parse_unit_rest(rest)

        new_done = was_done if done is None else bool(done)
        new_redo = was_redo if redo is None else bool(redo)
        new_mark = mark if done is None else ("x" if new_done else " ")
        new_rest = rest if redo is None else _apply_redo_marker(rest, want_redo=new_redo)

        prefix = body[: um.start("mark")]
        between = body[um.end("mark") : um.start("rest")]
        trail = body[um.end("rest") :]
        after = f"{prefix}{new_mark}{between}{new_rest}{trail}"
        before = body
        changed = before != after
        if changed:
            new_lines = list(lines)
            new_lines[idx] = after + nl
            new_text = "".join(new_lines)
        else:
            new_text = src
        return new_text, {
            "ok": True,
            "changed": changed,
            "module_id": mid,
            "unit_id": uid,
            "before": before,
            "after": after,
            "line": idx + 1,
            "done": new_done,
            "redo": new_redo,
        }

    return src, not_found


def catalog_entry(meta: dict) -> dict | None:
    """生成主题目录条目；无 path 返回 None。"""
    meta = meta or {}
    key = str(meta.get("path") or "").strip()
    if not key:
        return None
    label = str(meta.get("label") or "").strip() or key
    aliases = meta.get("aliases") or []
    if not isinstance(aliases, list):
        aliases = _parse_aliases(str(aliases))
    return {"key": key, "label": label, "aliases": list(aliases)}


def path_known_tokens(catalog: list[dict] | None) -> set[str]:
    """路径目录 → 已知 token 集合（key / label / aliases，大小写不敏感）。"""
    known: set[str] = set()
    for entry in catalog or []:
        if not isinstance(entry, dict):
            continue
        for raw in (
            [entry.get("key"), entry.get("label")]
            + list(entry.get("aliases") or [])
        ):
            s = str(raw or "").strip()
            if s:
                known.add(s.casefold())
    return known


def unclassified_week_topics(
    week_topics: list[dict] | None,
    catalog: list[dict] | None,
) -> list[dict]:
    """本周 learning_logs 主题中未命中路径 key/label/aliases 的条目（中性提示用）。

    匹配 ``topic_key`` 或 ``topic``（大小写不敏感）。返回原主题 dict 的浅拷贝列表，
    按 entries 降序、topic_key 升序（与 week_rollup 一致）。
    """
    known = path_known_tokens(catalog)
    out: list[dict] = []
    for t in week_topics or []:
        if not isinstance(t, dict):
            continue
        key = str(t.get("topic_key") or "").strip()
        label = str(t.get("topic") or "").strip()
        if key.casefold() in known or (label and label.casefold() in known):
            continue
        out.append(dict(t))
    out.sort(key=lambda x: (-int(x.get("entries") or 0), str(x.get("topic_key") or "")))
    return out


def estimation_coefficient(
    planned_hours: float | int | None,
    actual_hours: float | int | None,
) -> dict:
    """已完成单元预计时长 vs 实际投入 → 个人估算系数。

    ``coefficient = actual / planned``（planned>0 且 actual 有值）；
    缺一边时 ``coefficient`` 为 None。永不抛异常。
    """
    try:
        planned = float(planned_hours) if planned_hours is not None else None
    except (TypeError, ValueError):
        planned = None
    try:
        actual = float(actual_hours) if actual_hours is not None else None
    except (TypeError, ValueError):
        actual = None
    coef: float | None = None
    if planned is not None and planned > 0 and actual is not None:
        coef = round(actual / planned, 3)
    return {
        "planned_h": round(planned, 2) if planned is not None else None,
        "actual_h": round(actual, 2) if actual is not None else None,
        "coefficient": coef,
        "sample_ok": coef is not None,
    }


def _prereq_cycle(modules: list[dict]) -> list[str] | None:
    by_id = {m["id"]: [p for p in (m.get("prereqs") or []) if p] for m in modules if m.get("id")}
    visiting: set[str] = set()
    visited: set[str] = set()
    stack: list[str] = []

    def dfs(node: str) -> list[str] | None:
        if node in visited:
            return None
        if node in visiting:
            if node in stack:
                i = stack.index(node)
                return stack[i:] + [node]
            return [node]
        visiting.add(node)
        stack.append(node)
        for nxt in by_id.get(node, []):
            if nxt not in by_id:
                continue
            cyc = dfs(nxt)
            if cyc:
                return cyc
        stack.pop()
        visiting.discard(node)
        visited.add(node)
        return None

    for mid in by_id:
        cyc = dfs(mid)
        if cyc:
            return cyc
    return None


def validate_curriculum(
    cur: dict, *, static_keys: set[str] | None = None
) -> list[dict]:
    """校验必填 meta、未知/循环先修、重复单元号、静态主题冲突。"""
    issues: list[dict] = []
    cur = cur or {}
    meta = cur.get("meta") or {}
    modules = cur.get("modules") or []

    if not str(meta.get("path") or "").strip():
        issues.append({"level": "error", "code": "missing_path", "message": "缺少 path"})
    if not str(meta.get("label") or "").strip():
        issues.append({"level": "error", "code": "missing_label", "message": "缺少 label"})
    if not str(meta.get("start") or "").strip():
        issues.append({"level": "error", "code": "missing_start", "message": "缺少 start"})
    elif _parse_date(meta.get("start")) is None:
        issues.append(
            {
                "level": "error",
                "code": "bad_start",
                "message": f"start 日期无效: {meta.get('start')}",
            }
        )

    ids = {m.get("id") for m in modules if m.get("id")}
    for m in modules:
        for p in m.get("prereqs") or []:
            if p not in ids:
                issues.append(
                    {
                        "level": "error",
                        "code": "unknown_prereq",
                        "message": f"模块 {m.get('id')} 先修未知: {p}",
                        "module_id": m.get("id"),
                        "prereq": p,
                    }
                )

    cyc = _prereq_cycle(modules)
    if cyc:
        issues.append(
            {
                "level": "error",
                "code": "cyclic_prereq",
                "message": "先修成环: " + " -> ".join(cyc),
                "cycle": cyc,
            }
        )

    seen_global: dict[str, str] = {}
    for m in modules:
        mid = m.get("id") or "?"
        counts: dict[str, int] = {}
        for u in m.get("units") or []:
            uid = u.get("id")
            if not uid:
                continue
            counts[uid] = counts.get(uid, 0) + 1
            prev = seen_global.get(uid)
            if prev is not None and prev != mid:
                issues.append(
                    {
                        "level": "warning",
                        "code": "duplicate_unit_id",
                        "message": f"单元号重复: {uid}（{prev} 与 {mid}）",
                        "unit_id": uid,
                    }
                )
            else:
                seen_global[uid] = mid
        for uid, c in counts.items():
            if c > 1:
                issues.append(
                    {
                        "level": "error",
                        "code": "duplicate_unit_in_module",
                        "message": f"模块 {mid} 内单元号重复: {uid}",
                        "module_id": mid,
                        "unit_id": uid,
                    }
                )

    path = str(meta.get("path") or "").strip()
    if static_keys and path and path in static_keys:
        issues.append(
            {
                "level": "warning",
                "code": "static_key_conflict",
                "message": f"path 与静态 LEARNING_TOPICS 冲突: {path}",
                "path": path,
            }
        )

    return issues

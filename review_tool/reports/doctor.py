"""体检子命令：一次性回答「数据还准不准、全不全、新不新」。

    python -m review_tool doctor

检查项
------
1. 数据库：schema 版本 / 行数 / 完整性
2. 新鲜度：最新复盘距今多少天，是否该补录
3. 历史断更：相邻入库日间隔 > 1 天的空洞（建议性，不影响 is_healthy）
4. 对账：md 文件与数据库的日期集合双向差集（谁多谁少）
5. 归档来源：哪些记录只存在于「历史源复盘」，建议跑 import-history 升级
6. 完整度：核心字段缺失统计
7. 打卡归一化：是否还有未收敛到规范项的 other:* 记录
8. 训练日口径：缺失提示；与星期兜底不同只标「非故障」，不写「应为」
9. 运动时长来源：填报 / 描述折算 / 训练日未记录按 0 计 / 未记录 四者的天数分布
10. 分数一致性：库中四维/系统分与「按字段重算」的结果是否相符
11. 打卡对账：库里每条打卡能否在源 md 找到对应勾选（陈旧/重复条目）
12. 熔断检测：单维度连续低分 + 相对基线漂移
13. 打卡依从率骤降：近 N 日完成率相对此前基线骤降（建议性，不影响 is_healthy）
14. 体征：最新体征距今 / 体重单周突变 > 1.5kg（建议性，不影响 is_healthy）
15. R3 隔离：habit_logs.habit_key ∩ personal_tracks.item_key 不得有交集（影响 is_healthy）
16. 习惯断更：连续未完成 ≥ alert_days（建议性，不影响 is_healthy）
17. 习惯鲜度：habit_logs 最新日落后复盘最新日 ≥ N 天（建议性，不影响 is_healthy）
18. 独立指标统一段：体重偏离带 / 习惯鲜度 / 训练连续缺席（建议性；不改 fuse rc）
"""
from __future__ import annotations

import os
import re
import sys
from datetime import date as _date
from datetime import datetime, timedelta

from ..config import (
    ACTIVE_HABITS,
    ARCHIVE_SRC_DIR,
    BODY_TARGETS,
    FUSE_RULES,
    HABIT_FRESHNESS_LAG_DAYS,
    HISTORY_GAP_IGNORED_RANGES,
    INPUT_DIR,
    PROFILE,
    PROMISE_DECLINED_BUCKET,
    SETTINGS,
    TRACK_ADHERENCE_ALERT,
    get_llm_mode,
)
from ..core.body import (
    WEEK_SPIKE_KG,
    distance_to_target,
    spike_window_context,
    week_weight_spikes,
)
from ..core.habits import detect_gaps, key_overlap
from ..core.llm_contract import CONTRACT_DATA_FIELDS
from ..core.score import (
    compute_health_score,
    compute_learn_score,
    compute_life_score,
    compute_work_score,
    system_score_from,
)
from ..pipeline.llm_runlog import default_llm_last_run_path, read_llm_last_run
from ..storage.db import SCHEMA_VERSION, init_db, load_body_metrics, load_habit_logs
from .analyze import completeness
from .fuse import find_fuses


def habit_track_key_overlap(conn) -> list[str]:
    """R3：库内 habit_key ∩ item_key 交集（有序）；空 = 隔离完好。"""
    tables = {
        r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )
    }
    if "habit_logs" not in tables or "personal_tracks" not in tables:
        return []
    hkeys = {
        r[0] for r in conn.execute("SELECT DISTINCT habit_key FROM habit_logs")
    }
    tkeys = {
        r[0] for r in conn.execute("SELECT DISTINCT item_key FROM personal_tracks")
    }
    return key_overlap(hkeys, tkeys)


def habit_gap_status(conn, *, today: str) -> dict:
    """习惯断更（建议性）。返回 ``{"as_of", "gaps", "count", "empty"}``。

    ⚠️ **空表 ≠ 全部断更**：``habit_logs`` 一条都没有时，``detect_gaps`` 会把每个习惯
    的每一天都算作「未完成」→ 目录内所有习惯**全部**触发告警，读起来像「习惯全废了」，
    而真相是「日志还没同步」。这里先短路（与 ``reports/habits.py`` 的空表处理对齐），
    由渲染层提示同步动作。
    """
    tables = {
        r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )
    }
    if "habit_logs" not in tables:
        return {"as_of": today, "gaps": [], "count": 0, "empty": True}
    rows = [dict(r) for r in load_habit_logs(conn)]
    if not rows:
        return {"as_of": today, "gaps": [], "count": 0, "empty": True}
    as_of = max((r["date"] for r in rows), default=today)
    # 断更按「有日志的最近日」计更稳；若完全无日志则用 today
    check_as = as_of or today
    # 只看启用中的习惯（config.ACTIVE_HABITS）：已停用项的断更不再报警
    gaps = detect_gaps(rows, as_of=check_as, items=ACTIVE_HABITS)
    return {"as_of": check_as, "gaps": gaps, "count": len(gaps), "empty": False}


# 训练连续缺席：近端连续 training_day=1 且无 training_sessions 的天数阈值
_TRAINING_ABSENCE_ALERT_DAYS = 3


def training_absence_status(
    conn, *, alert_days: int = _TRAINING_ABSENCE_ALERT_DAYS,
) -> dict:
    """训练连续缺席（建议性）：从最新复盘日往回，连续「训练日=1 且无课次」天数。

    可复算：对照 ``daily_reviews.training_day`` 与 ``training_sessions.date``。
    """
    tables = {
        r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )
    }
    if "daily_reviews" not in tables:
        return {"streak": 0, "alert": False, "days": [], "threshold": alert_days}
    session_dates: set[str] = set()
    if "training_sessions" in tables:
        session_dates = {
            r[0] for r in conn.execute(
                "SELECT DISTINCT date FROM training_sessions"
            )
        }
    rows = conn.execute(
        "SELECT date, training_day FROM daily_reviews ORDER BY date DESC"
    ).fetchall()
    absent: list[str] = []
    for d, td in rows:
        if td != 1:
            # 非训练日打断「连续缺席」计数
            if absent:
                break
            continue
        if d in session_dates:
            break
        absent.append(d)
    absent.reverse()
    streak = len(absent)
    return {
        "streak": streak,
        "alert": streak >= alert_days,
        "days": absent,
        "threshold": alert_days,
        "latest_absent": absent[-1] if absent else None,
    }


def independent_metrics_status(conn, *, today: str,
                               body: dict | None = None,
                               habit_freshness: dict | None = None,
                               habit_gaps: dict | None = None) -> dict:
    """独立指标统一汇总（FR-G5 / M42）：体重偏离 / 习惯鲜度 / 训练缺席。

    复用既有判定，不另写第二套阈值；**不**影响 ``is_healthy`` / ``fuse`` rc。
    """
    body = body if body is not None else body_status(conn, today=today)
    hf = (habit_freshness if habit_freshness is not None
          else habit_freshness_status(conn))
    hg = (habit_gaps if habit_gaps is not None
          else habit_gap_status(conn, today=today))
    ta = training_absence_status(conn)

    # 体重偏离目标带：最新体重 vs BODY_TARGETS
    weight_alert = None
    rows = load_body_metrics(conn)
    if rows and rows[-1]["weight_kg"] is not None:
        w = float(rows[-1]["weight_kg"])
        dist = distance_to_target(
            w,
            BODY_TARGETS.get("weight_kg_low"),
            BODY_TARGETS.get("weight_kg_high"),
        )
        spikes = body.get("spikes") or []
        if dist is not None and dist != 0:
            weight_alert = {
                "kind": "band",
                "date": rows[-1]["date"],
                "weight_kg": w,
                "distance": dist,
                "note": (
                    f"低于下限 {abs(dist):.2f} kg" if dist < 0
                    else f"高于上限 {abs(dist):.2f} kg"
                ),
            }
        elif spikes:
            sp = spikes[-1]
            weight_alert = {
                "kind": "spike",
                "date": sp["next"],
                "weight_kg": sp.get("to_kg"),
                "distance": sp["delta"],
                "note": (
                    f"{sp['prev']}→{sp['next']} 波动 {sp['delta']:+.2f} kg"
                    f"（阈值 ≥{WEEK_SPIKE_KG}）"
                ),
            }

    return {
        "weight": weight_alert,
        "habit_freshness": hf,
        "habit_gaps_count": (hg.get("count") or 0) if not hg.get("empty") else 0,
        "habit_stale": bool(hf.get("stale") or hf.get("empty")),
        "training_absence": ta,
    }


def habit_freshness_status(
    conn, *, lag_days: int = HABIT_FRESHNESS_LAG_DAYS,
) -> dict:
    """习惯鲜度（建议性）：``habit_logs`` 最新日落后复盘最新日 ≥ ``lag_days``。

    返回 ``{review_latest, habit_latest, lag_days, lag, stale, empty, threshold}``。
    空表 / 无复盘 → ``stale=False`` 但 ``empty=True``（渲染层提示同步，不算「落后」数字）。
    """
    tables = {
        r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )
    }
    rev = conn.execute("SELECT MAX(date) FROM daily_reviews").fetchone()[0]
    if "habit_logs" not in tables:
        return {
            "review_latest": rev, "habit_latest": None,
            "lag_days": None, "lag": None, "stale": False,
            "empty": True, "threshold": lag_days,
        }
    hab = conn.execute("SELECT MAX(date) FROM habit_logs").fetchone()[0]
    if not rev or not hab:
        return {
            "review_latest": rev, "habit_latest": hab,
            "lag_days": None, "lag": None, "stale": False,
            "empty": hab is None, "threshold": lag_days,
        }
    lag = (_date.fromisoformat(rev) - _date.fromisoformat(hab)).days
    return {
        "review_latest": rev, "habit_latest": hab,
        "lag_days": lag, "lag": lag, "stale": lag >= lag_days,
        "empty": False, "threshold": lag_days,
    }

# 只认可「文件名主干 = 纯日期」的日复盘。历史上用 ``search`` 抓文件名里第一段日期，
# 会把 ``周总结-W36-2026-08-31_09-06.md`` 误当成 08-31 的日复盘 —— 于是当 08-31
# 的日文档真的缺失时，对账反而报「一致」（假阴性）。改为逐文件校验主干是否恰为
# 一个日期，周/月汇总自然被排除。
_DATE_STEM = re.compile(r"^(\d{4}-\d{2}-\d{2})$")

# 归档目录名（相对 input_dir），与 config.ARCHIVE_SRC_DIR 保持一致
ARCHIVE_SRC_NAME = os.path.basename(ARCHIVE_SRC_DIR)


def _date_from_filename(name: str) -> str | None:
    """文件名主干恰为 ``YYYY-MM-DD`` 才返回该日期，否则 None（排除周/月汇总等）。"""
    stem = os.path.splitext(os.path.basename(name))[0]
    m = _DATE_STEM.match(stem)
    return m.group(1) if m else None


# 收件箱素材文件名里的日期：``clickup-素材-2026-10-12.md`` /
# ``截图-2026-10-15-睡眠7h37m质量85.jpg`` / ``素材提取-2026-10-02_10-09.md``。
# 与 ``_DATE_STEM`` 不同：这里**允许日期出现在名字任意位置**，且可能多段（区间素材）。
_DATE_ANY = re.compile(r"\d{4}-\d{2}-\d{2}")


def _dates_in_name(name: str) -> set[str]:
    """提取文件名里出现的所有 ``YYYY-MM-DD``（可能为空集）。"""
    return set(_DATE_ANY.findall(os.path.splitext(os.path.basename(name))[0]))


def _dates_from_dir(directory: str) -> set[str]:
    """从目录下文件名里提取日期集合（只认主干纯日期的日复盘）。"""
    out: set[str] = set()
    if not os.path.isdir(directory):
        return out
    for name in os.listdir(directory):
        if name.endswith(".md"):
            d = _date_from_filename(name)
            if d:
                out.add(d)
    return out


# ---------------------------------------------------------------------------
# 分数一致性：把「库里的四维分」与「按当前规则从字段重算的结果」逐行比对
# ---------------------------------------------------------------------------

# 维度列 -> 展示名 -> 重算函数
_DIM_COMPUTERS = [
    ("health_score", "健康", compute_health_score),
    ("work_score", "工作", compute_work_score),
    ("learn_score", "学习", compute_learn_score),
    ("life_score", "生活", compute_life_score),
]


def stale_track_rows(conn) -> list[dict]:
    """库中打卡行在源 md 里找不到对应文本（陈旧 / 重复条目）。

    md 是打卡的唯一来源，但 upsert 只增不删 —— 源文本的规范 ID 一变，旧键就永久
    留在库里（例如 Move Free 由裸 ``movefree`` 变成 ``movefree@noon`` +
    ``movefree@evening``），同一剂量被重复计入依从率。这里只**报告**，
    清理走 `python -m review_tool ingest --prune-tracks`。
    """
    from ..pipeline.parse import parse_file
    tracks_by_date: dict[str, list[tuple[str, str]]] = {}
    for r in conn.execute(
        "SELECT date, track_key, item FROM personal_tracks ORDER BY date, track_key"
    ):
        tracks_by_date.setdefault(r["date"], []).append((r["track_key"], r["item"]))
    if not tracks_by_date:
        return []
    out: list[dict] = []
    for row in conn.execute(
        "SELECT date, raw_path FROM daily_reviews ORDER BY date"
    ):
        date, path = row["date"], row["raw_path"]
        day_tracks = tracks_by_date.get(date)
        if not day_tracks or not path or not os.path.exists(path):
            continue
        parsed = parse_file(path)
        if not parsed.get("_tracks_section"):
            continue          # 章节缺失 → 解析结果不能当权威集合，跳过
        keep = {t[1] for t in parsed.get("_personal_tracks", [])}
        for track_key, item in day_tracks:
            if track_key not in keep:
                out.append({"date": date, "track_key": track_key, "item": item})
    return out


def _num_differs(a, b, tol: float) -> bool:
    """两个数值不同（一方 None 另一方非 None 也算不同）。"""
    if a is None and b is None:
        return False
    if a is None or b is None:
        return True
    return abs(float(a) - float(b)) > tol


def score_drift(conn, *, tol: float = 1e-9) -> list[dict]:
    """重算四维 + 系统分并与库中存值比对，返回不一致明细。

    为什么需要：v1.4.0 起「库为准、文档由库渲染」，但 ingest 仍会读回 md 数据块里
    写的分数（保留字段供人阅读）。若有人手改了 md 里的分数、或某个维度规则变了却
    没重算历史，库里的值就会与「按字段重算」的结果不符 —— 这正是需要被看见的
    静默漂移。此处只做**只读**检测，不改库。
    """
    out: list[dict] = []
    for row in conn.execute("SELECT * FROM daily_reviews ORDER BY date"):
        rec = dict(row)
        recomp = {col: fn(rec) for col, _label, fn in _DIM_COMPUTERS}
        recomp["system_score"] = system_score_from(recomp)
        for col, label, _fn in _DIM_COMPUTERS + [("system_score", "系统", None)]:
            stored, new = rec.get(col), recomp.get(col)
            if _num_differs(stored, new, tol):
                out.append({
                    "date": rec["date"], "dim": label, "col": col,
                    "stored": stored, "recomputed": new,
                })
    return out


def _expected_training_day(date_str: str) -> int:
    wd = datetime.strptime(date_str, "%Y-%m-%d").weekday()
    return 1 if wd in PROFILE["training_weekdays"] else 0


def _gap_ignored(prev: str, nxt: str) -> bool:
    """该空洞是否落在「已明确放弃补录」的区间内（``config.HISTORY_GAP_IGNORED_RANGES``）。"""
    for lo, hi in HISTORY_GAP_IGNORED_RANGES:
        if prev >= lo and nxt <= hi:
            return True
    return False


def history_gaps(dates: list[str] | set[str]) -> list[dict]:
    """相邻入库日间隔 > 1 天的空洞清单。

    每项：``{"prev": 起日, "next": 止日, "missing": 缺失天数}``，
    其中缺失天数 = (止日 - 起日).days - 1。建议性提示，不参与 ``is_healthy``。

    落在 ``config.HISTORY_GAP_IGNORED_RANGES`` 内的空洞**不再返回**
    （用户 2026-11-16 定调：7~8 月那 19 天放弃补录，不再提示）。
    """
    ordered = sorted(dates)
    out: list[dict] = []
    for a, b in zip(ordered, ordered[1:], strict=False):
        da = datetime.strptime(a, "%Y-%m-%d").date()
        db = datetime.strptime(b, "%Y-%m-%d").date()
        missing = (db - da).days - 1
        if missing > 0 and not _gap_ignored(a, b):
            out.append({"prev": a, "next": b, "missing": missing})
    return out


def body_status(conn, *, today: str) -> dict:
    """体征建议性体检：最新记录距今 + 体重单周突变。

    不参与 ``is_healthy``。返回::

        {
          "count": int,
          "latest_date": str|None,
          "stale_days": int|None,
          "spikes": [{"prev":..,"next":..,"delta":..}, ...],
        }
    """
    rows = load_body_metrics(conn)
    latest_date = rows[-1]["date"] if rows else None
    stale_days = None
    if latest_date:
        stale_days = (
            datetime.strptime(today, "%Y-%m-%d")
            - datetime.strptime(latest_date, "%Y-%m-%d")
        ).days

    # 体重序列：复用 core.body.week_weight_spikes（R1 / M41）
    weights = [
        (r["date"], float(r["weight_kg"]))
        for r in rows if r["weight_kg"] is not None
    ]
    spikes = week_weight_spikes(weights, threshold=WEEK_SPIKE_KG)
    # 并联同窗运动 / 热量（只陈述）
    day_rows = [
        dict(r) for r in conn.execute(
            "SELECT date, exercise_min, diet_kcal FROM daily_reviews "
            "ORDER BY date"
        )
    ]
    for sp in spikes:
        sp["context"] = spike_window_context(sp, day_rows)
    return {
        "count": len(rows),
        "latest_date": latest_date,
        "stale_days": stale_days,
        "spikes": spikes,
        "spike_threshold": WEEK_SPIKE_KG,
    }


def promise_coverage(conn, *, days: int = 30, today: str | None = None) -> dict:
    """近 N 天「承诺填写」覆盖：有复盘的天里，多少天真的写了改进点/Top 3。

    M29 的副产品。实测 79 天里 75 处写的是「空 / 忘记了 / 无」这类占位，
    也就是**「写复盘」这个动作本身有空转**。这项只数库里的行，零误报。

    v1.37.0 起区分三种日子（D1 / 用户 2026-10-21 拍板）：
    - ``promised_days`` 真写了承诺
    - ``declined_days`` 明写「今天不设」——**是决定**，不是欠账
    - ``blank_days``    章节在、内容空 —— **这才是空转**

    混为一谈的话，一个天天写「今天不设」的人会跟一个天天留白的人报一样的数，
    而这两件事的意思完全相反。
    """
    today = today or _date.today().isoformat()
    start = (
        datetime.strptime(today, "%Y-%m-%d") - timedelta(days=max(days, 1) - 1)
    ).strftime("%Y-%m-%d")
    reviewed = conn.execute(
        "SELECT COUNT(*) FROM daily_reviews WHERE date BETWEEN ? AND ?",
        (start, today),
    ).fetchone()[0]
    promised_days = conn.execute(
        "SELECT COUNT(DISTINCT date) FROM promises WHERE date BETWEEN ? AND ? "
        "AND (bucket IS NULL OR bucket != ?)",
        (start, today, PROMISE_DECLINED_BUCKET),
    ).fetchone()[0]
    declined_days = conn.execute(
        "SELECT COUNT(*) FROM ("
        "  SELECT date FROM promises WHERE date BETWEEN ? AND ? "
        "  GROUP BY date HAVING SUM(bucket = ?) = COUNT(*)"
        ")",
        (start, today, PROMISE_DECLINED_BUCKET),
    ).fetchone()[0]
    declined_rows = conn.execute(
        "SELECT COUNT(*) FROM promises WHERE date BETWEEN ? AND ? AND bucket = ?",
        (start, today, PROMISE_DECLINED_BUCKET),
    ).fetchone()[0]
    by_kind = {
        r[0]: r[1]
        for r in conn.execute(
            "SELECT kind, COUNT(*) FROM promises WHERE date BETWEEN ? AND ? "
            "AND (bucket IS NULL OR bucket != ?) GROUP BY kind",
            (start, today, PROMISE_DECLINED_BUCKET),
        )
    }
    return {
        "days": days,
        "start": start,
        "end": today,
        "reviewed": reviewed,
        "with_promises": promised_days,
        "declined_days": declined_days,
        "declined_rows": declined_rows,
        "missing": max(reviewed - promised_days - declined_days, 0),
        "improvement": by_kind.get("improvement", 0),
        "plan": by_kind.get("plan", 0),
        "total": sum(by_kind.values()),
    }


def _track_rate(conn, start: str, end: str) -> tuple[float | None, int, int]:
    """闭区间 ``[start, end]`` 内 personal_tracks 完成率。

    返回 ``(rate, done_n, total_n)``；无行时 rate 为 None。
    """
    row = conn.execute(
        "SELECT COALESCE(SUM(done), 0), COUNT(*) FROM personal_tracks "
        "WHERE date BETWEEN ? AND ?",
        (start, end),
    ).fetchone()
    done_n, total_n = int(row[0]), int(row[1])
    if total_n == 0:
        return None, 0, 0
    return done_n / total_n, done_n, total_n


def track_adherence_cliff(
    conn,
    *,
    as_of: str,
    recent_days: int | None = None,
    baseline_days: int | None = None,
    drop: float | None = None,
) -> dict | None:
    """近周打卡完成率相对此前基线是否骤降。

    窗口对齐 ``as_of``（含当日）：近 ``recent_days`` 日 vs 再往前 ``baseline_days`` 日。
    两侧都有打卡行、且 ``baseline_rate - recent_rate >= drop`` 时 ``triggered=True``。
    建议性检测，不参与 ``is_healthy``。无足够数据时返回 ``None``。
    """
    cfg = TRACK_ADHERENCE_ALERT
    recent_days = recent_days if recent_days is not None else cfg["recent_days"]
    baseline_days = baseline_days if baseline_days is not None else cfg["baseline_days"]
    drop = drop if drop is not None else cfg["drop"]

    end = datetime.strptime(as_of, "%Y-%m-%d").date()
    recent_start = end - timedelta(days=recent_days - 1)
    baseline_end = recent_start - timedelta(days=1)
    baseline_start = baseline_end - timedelta(days=baseline_days - 1)

    recent_rate, recent_done, recent_n = _track_rate(
        conn, recent_start.isoformat(), end.isoformat()
    )
    baseline_rate, baseline_done, baseline_n = _track_rate(
        conn, baseline_start.isoformat(), baseline_end.isoformat()
    )
    if recent_rate is None or baseline_rate is None:
        return None

    delta = baseline_rate - recent_rate
    return {
        "as_of": as_of,
        "recent_days": recent_days,
        "baseline_days": baseline_days,
        "drop": drop,
        "recent_start": recent_start.isoformat(),
        "recent_end": end.isoformat(),
        "baseline_start": baseline_start.isoformat(),
        "baseline_end": baseline_end.isoformat(),
        "recent_rate": round(recent_rate, 4),
        "baseline_rate": round(baseline_rate, 4),
        "recent_done": recent_done,
        "recent_n": recent_n,
        "baseline_done": baseline_done,
        "baseline_n": baseline_n,
        "delta": round(delta, 4),
        "triggered": delta >= drop,
    }


# 控台标记：UTF-8 可用时用符号；GBK/ascii 等降级为 ASCII，避免 UnicodeEncodeError
_MARK_UNICODE = {
    "ok": "✓",
    "warn": "⚠️",
    "crit": "🔴",
    "up": "▲",
    "down": "▼",
}
_MARK_ASCII = {
    "ok": "[OK]",
    "warn": "[!]",
    "crit": "[x]",
    "up": "^",
    "down": "v",
}


def _encoding_supports(encoding: str | None, sample: str) -> bool:
    """``encoding`` 能否安全 encode ``sample``（None / 未知视为不安全）。"""
    if not encoding:
        return False
    try:
        sample.encode(encoding)
        return True
    except (LookupError, UnicodeEncodeError):
        return False


def marks_for_encoding(encoding: str | None = None) -> dict[str, str]:
    """按编码选择 OK/警告等标记；默认读 ``sys.stdout.encoding``。"""
    enc = encoding if encoding is not None else getattr(sys.stdout, "encoding", None)
    # 任一必需符号不可编码 → 整套降级（避免混用半套 Unicode）
    if all(_encoding_supports(enc, ch) for ch in _MARK_UNICODE.values()):
        return dict(_MARK_UNICODE)
    return dict(_MARK_ASCII)


def llm_observability(*, settings=None) -> dict:
    """LLM 可观测摘要（建议性；不含密钥 / 正文）。供 diagnose / render 共用。"""
    s = SETTINGS if settings is None else settings
    mode = get_llm_mode() if settings is None else getattr(s, "llm_mode", "workbuddy")
    key = (getattr(s, "deepseek_api_key", "") or "").strip()
    last = read_llm_last_run()
    return {
        "mode": mode,
        "deepseek_key_configured": bool(key),
        "key_hint": "已配置" if key else "未配置",
        "last_run": last,
        "last_run_path": default_llm_last_run_path(),
        "contract_field_count": len(CONTRACT_DATA_FIELDS),
        "advice": _llm_advice(mode, bool(key), last),
    }


def _llm_advice(mode: str, key_ok: bool, last: dict | None) -> list[str]:
    """可操作建议列表（无密钥）。"""
    tips: list[str] = []
    if mode == "deepseek":
        if not key_ok:
            tips.append(
                "mode=deepseek 但 DEEPSEEK_API_KEY 未配置 → 写入 local/.env 后重试；"
                "勿把密钥贴进对话/报告/git"
            )
        else:
            tips.append(
                "可用: python -m review_tool llm-day --image 图 --date 日 "
                "[可重复 --image] [--review]；或分拆 llm-vision / llm-review；"
                "默认 dry-run，人审后 ingest"
            )
            tips.append(
                "体脂率可选：无体脂秤/设备时留空合法，禁止伪造；"
                "doctor 不因缺体脂判不健康"
            )
    else:
        tips.append(
            "mode=workbuddy：读图/写评价由宿主按 daily-review-intake + "
            "llm-host-contract 履约；不要调 llm-review / llm-vision（会拒绝）"
        )
        tips.append("仓库无 WorkBuddy HTTP API / SDK 可调；勿假装有进程内宿主接口")
    if last:
        if last.get("ok") is False:
            kind = last.get("error_kind") or "error"
            summary = last.get("error_summary") or "（无摘要）"
            tips.append(
                f"最近一次 {last.get('command', 'llm')} 失败"
                f"（{kind}）：{summary}"
            )
        miss = last.get("missing_fields") or []
        opt_miss = last.get("optional_missing") or []
        cmd = last.get("command") or ""
        if miss and cmd in ("llm-vision", "llm-day"):
            tips.append(
                "最近读图缺字段（留空合法，勿估算）："
                + ", ".join(miss[:12])
                + ("…" if len(miss) > 12 else "")
            )
        if "体脂率" in (opt_miss or []) or (
            isinstance(opt_miss, list) and any("体脂" in str(x) for x in opt_miss)
        ):
            tips.append(
                "体脂率未识别：属可选缺测（无设备可跳过）；建议性提示，不影响数据健康"
            )
        elif opt_miss and cmd in ("llm-vision", "llm-day"):
            tips.append(
                "最近读图可选字段空缺（建议性）："
                + ", ".join(str(x) for x in opt_miss[:8])
            )
        if last.get("ok") and last.get("command"):
            tips.append(
                f"最近成功：{last.get('command')} · day={last.get('day')}"
                f" · {last.get('ts', '')}"
            )
    else:
        tips.append(
            f"尚无 local LLM 运行摘要（落点 {default_llm_last_run_path()}；"
            "跑过 llm-review / llm-vision 后会出现）"
        )
    return tips


def diagnose(db_path: str | None = None, input_dir: str | None = None,
             *, today: str | None = None, conn=None) -> dict:
    """执行体检并返回结构化结果（不打印），便于测试与复用。

    :param conn: 可选外部连接（如 Web API 的只读连接）。传入时**不**调用
        ``init_db``（不建库、不迁移），且不由本函数关闭，生命周期归调用方。
    """
    input_dir = input_dir or INPUT_DIR
    today = today or _date.today().isoformat()
    owns_conn = conn is None
    if owns_conn:
        conn = init_db(db_path)

    result: dict = {}
    result["llm"] = llm_observability()
    try:
        result["schema_version"] = conn.execute("PRAGMA user_version").fetchone()[0]
        result["schema_expected"] = SCHEMA_VERSION
        result["integrity"] = conn.execute("PRAGMA integrity_check").fetchone()[0]
        result["rows"] = conn.execute("SELECT COUNT(*) FROM daily_reviews").fetchone()[0]
        result["tracks"] = conn.execute("SELECT COUNT(*) FROM personal_tracks").fetchone()[0]

        latest = conn.execute("SELECT MAX(date) FROM daily_reviews").fetchone()[0]
        result["latest_date"] = latest
        result["stale_days"] = (
            (datetime.strptime(today, "%Y-%m-%d") - datetime.strptime(latest, "%Y-%m-%d")).days
            if latest else None
        )

        # 对账
        db_dates = {r[0] for r in conn.execute("SELECT date FROM daily_reviews")}
        # 历史断更（相邻入库日空洞；建议性，不拦 is_healthy）
        result["history_gaps"] = history_gaps(db_dates)
        std_dates: set[str] = set()
        for root, _dirs, files in os.walk(input_dir):
            rel = os.path.relpath(root, input_dir)
            if any(p in ("收件箱", "历史源复盘") for p in rel.split(os.sep)):
                continue
            for f in files:
                if f.endswith(".md"):
                    d = _date_from_filename(f)
                    if d:
                        std_dates.add(d)
        arch_dates = _dates_from_dir(os.path.join(input_dir, ARCHIVE_SRC_NAME))

        result["orphan_in_db"] = sorted(db_dates - std_dates - arch_dates)
        result["not_ingested"] = sorted(std_dates - db_dates)
        result["archive_only"] = sorted(db_dates - std_dates)

        # 完整度
        rate, missing = completeness(conn, "1=1", ())
        result["completeness"] = round(rate, 4)
        result["missing_fields"] = missing

        # 打卡归一化
        uncollapsed = conn.execute(
            "SELECT item_key, COUNT(*) FROM personal_tracks "
            "WHERE item_key LIKE 'other:%' GROUP BY item_key ORDER BY 2 DESC"
        ).fetchall()
        result["unnormalized_tracks"] = [(r[0], r[1]) for r in uncollapsed]

        # 运动时长来源（填报 / 描述折算 / 训练日未记录按 0 计 / 未记录）
        rec, der, zer, miss = conn.execute(
            "SELECT "
            "  SUM(CASE WHEN exercise_min IS NOT NULL "
            "           AND COALESCE(exercise_src, 'record') NOT IN ('derived', 'zero') THEN 1 ELSE 0 END), "
            "  SUM(CASE WHEN exercise_src='derived' THEN 1 ELSE 0 END), "
            "  SUM(CASE WHEN exercise_src='zero' THEN 1 ELSE 0 END), "
            "  SUM(CASE WHEN exercise_min IS NULL THEN 1 ELSE 0 END) "
            "FROM daily_reviews"
        ).fetchone()
        result["exercise_sources"] = {
            "recorded": rec or 0, "derived": der or 0,
            "zero": zer or 0, "missing": miss or 0,
        }

        # 训练日口径
        drift = []
        for row in conn.execute("SELECT date, training_day FROM daily_reviews"):
            d, td = row[0], row[1]
            if td is None:
                drift.append((d, "缺失"))
            elif td != _expected_training_day(d):
                drift.append((
                    d,
                    f"记录 {td}，离线兜底 {_expected_training_day(d)}（非故障）",
                ))
        result["training_day_drift"] = drift

        # 收件箱
        inbox = os.path.join(input_dir, "收件箱")
        # 只统计素材文件：忽略隐藏文件、说明文档（README）与 _ 前缀辅助文件。
        # v1.33.2：按「素材日期是否已入库」区分**已消化**与**待处理** —— 素材按规约
        # 整理完不删除（原文留档），旧口径把留档永久算作「待处理」，导致这条告警恒真。
        inbox_names = (
            [
                f for f in os.listdir(inbox)
                if not f.startswith((".", "_")) and f != "README.md"
                # 只统计素材文件：`已处理/` 是系统归档目录，不是待办素材（恒真告警，v1.83.1）
                and os.path.isfile(os.path.join(inbox, f))
            ]
            if os.path.isdir(inbox) else []
        )
        consumed: list[str] = []
        pending: list[str] = []
        for f in inbox_names:
            ds = _dates_in_name(f)
            # 全部日期都已在库 → 已消化；无日期（无法判定）也算待处理
            (consumed if ds and ds <= db_dates else pending).append(f)
        result["inbox_files"] = len(inbox_names)
        result["inbox_consumed"] = len(consumed)
        result["inbox_pending"] = sorted(pending)

        # 熔断检测（与数据健康无关，属「人生指标」告警，故不参与 is_healthy）
        result["fuse"] = find_fuses(conn)

        # 分数一致性：库值 vs 字段重算（只读检测，不参与 is_healthy —— 手填覆盖属合法）
        result["score_drift"] = score_drift(conn)

        # 打卡对账：库中打卡行在源 md 找不到对应文本（陈旧/重复条目）
        result["stale_tracks"] = stale_track_rows(conn)

        # 打卡依从率骤降（建议性；锚点取库最新日，避免「今天」无入库时窗口空）
        cliff_as_of = latest or today
        result["track_adherence_cliff"] = (
            track_adherence_cliff(conn, as_of=cliff_as_of) if cliff_as_of else None
        )

        # 体征（建议性：最新距今 / 单周突变；不影响 is_healthy）
        result["body"] = body_status(conn, today=today)

        # 承诺覆盖（建议性：近 30 天有复盘却没写改进点/Top 3 的天数）
        result["promise_coverage"] = promise_coverage(conn, today=today)

        # R3：habit_logs ↔ personal_tracks key 隔离（交集非空 → 不健康）
        result["habit_track_overlap"] = habit_track_key_overlap(conn)

        # 习惯断更（建议性；不影响 is_healthy）
        result["habit_gaps"] = habit_gap_status(conn, today=today)
        # 习惯鲜度（建议性；落后 ≥ N 天）
        result["habit_freshness"] = habit_freshness_status(conn)
        # 独立指标统一段（FR-G5 / M42；建议性；不改 fuse rc / is_healthy）
        result["independent"] = independent_metrics_status(
            conn, today=today,
            body=result["body"],
            habit_freshness=result["habit_freshness"],
            habit_gaps=result["habit_gaps"],
        )
        # 今日能否收工红绿灯（建议性；不改 is_healthy）
        from .day_close import assess_day_ready

        ready_day = today
        # 优先「被复盘日」：执行日的昨日（日常收工看昨天）
        try:
            yday = (
                datetime.strptime(today, "%Y-%m-%d") - timedelta(days=1)
            ).strftime("%Y-%m-%d")
            ready_day = yday
        except ValueError:
            ready_day = result.get("latest_date") or today
        result["day_ready"] = assess_day_ready(
            ready_day, db_path=db_path, input_dir=input_dir, conn=conn,
        )
    finally:
        if owns_conn:
            conn.close()
    return result


def render(result: dict, *, encoding: str | None = None) -> str:
    """把体检结果渲染成可读文本。

    ``encoding``：控台编码；默认读 ``sys.stdout.encoding``。若无法安全输出
    ✓ / ⚠️ 等符号，整套降级为 ``[OK]`` / ``[!]`` / ``[x]``（Windows GBK 控台）。
    """
    m = marks_for_encoding(encoding)
    ok, warn, crit = m["ok"], m["warn"], m["crit"]
    L: list[str] = []

    L.append("=" * 52)
    L.append("DailyLumen 体检报告")
    L.append("=" * 52)

    L.append("")
    L.append("[第三方集成]")
    try:
        from ..config import INTEGRATIONS
        from ..integrations.flags import is_enabled as _integ_on
        from ..integrations.last_error import (
            default_last_error_path,
            read_last_error,
        )
        any_on = False
        for name in ("clickup", "keepstrong", "deepseek", "weread"):
            on = _integ_on(name) if name in INTEGRATIONS else True
            any_on = any_on or on
            mark = ok if on else warn
            L.append(f"  {mark} {name}: {'开' if on else '关'}"
                     + ("" if on else "（CLI 不发网；见 INTEGRATION_*_ENABLED；"
                                     "关断时勿把缺素材当库病）"))
        last_err = read_last_error()
        err_path = default_last_error_path()
        if last_err and last_err.get("ok") is False:
            integ = last_err.get("integration") or "?"
            # 该集成已关：只提示开关态，不把 last-error 当「缺数据」假阳性
            integ_on = _integ_on(integ) if integ in INTEGRATIONS else True
            if integ_on:
                L.append(
                    f"  {warn} 最近失败 : {integ} · "
                    f"{last_err.get('command') or ''} · "
                    f"{last_err.get('error_kind') or '?'}"
                    + (
                        f" · HTTP {last_err.get('http_code')}"
                        if last_err.get("http_code") is not None
                        else ""
                    )
                )
                if last_err.get("error_summary"):
                    L.append(f"  失败摘要   : {last_err.get('error_summary')}")
                if last_err.get("hint"):
                    L.append(f"  → {last_err.get('hint')}")
            else:
                L.append(
                    f"  {ok} 最近失败指针已忽略（{integ} 已关；"
                    f"见 {err_path}）"
                )
        elif any_on:
            L.append(f"  最近失败   : （无 {err_path}）")
    except Exception as e:  # 兜底：体检自身不因开关段失败
        L.append(f"  {warn} 集成开关读取失败: {type(e).__name__}")

    L.append("")
    L.append("[LLM 模式]")
    llm = result.get("llm") or llm_observability()
    _llm = llm.get("mode") or get_llm_mode()
    L.append(
        f"  当前 mode : {_llm}"
        "（互斥；workbuddy=宿主代劳 / deepseek=仓库调 API）"
    )
    if _llm == "deepseek":
        L.append(
            f"  DEEPSEEK_API_KEY : {llm.get('key_hint', '未配置')}"
            "（仅显示是否已配置，永不打印密钥）"
        )
        L.append(
            "  deepseek CLI : llm-day（多图+可选 --review）或 llm-vision / llm-review；"
            "支持 --diff；默认 dry-run；体脂率可选勿伪造；"
            "写盘带草稿/pending 标记，ingest 默认跳过至人审"
        )
    else:
        L.append(
            "  workbuddy   : 读图 / 写评价走宿主 + daily-review-intake / "
            "llm-host-contract；勿调 llm-review / llm-vision"
        )
        L.append("  说明       : 无 WorkBuddy HTTP API；勿在仓库内调宿主 SDK")
    last = llm.get("last_run")
    if last:
        ok_mark = ok if last.get("ok") else warn
        L.append(
            f"  最近运行   : {ok_mark} {last.get('command')} · "
            f"day={last.get('day')} · ok={last.get('ok')} · "
            f"{last.get('ts', '')}"
        )
        if last.get("ok") is False and last.get("error_summary"):
            L.append(f"  失败摘要   : {last.get('error_kind')}: "
                     f"{last.get('error_summary')}")
        miss = last.get("missing_fields") or []
        if miss:
            L.append("  契约缺字段 : " + ", ".join(miss[:10])
                     + ("…" if len(miss) > 10 else "")
                     + "（留空合法，勿估算）")
    else:
        L.append(f"  最近运行   : （无 {llm.get('last_run_path', 'local/llm_last_run.json')}）")
    for tip in llm.get("advice") or []:
        L.append(f"  → {tip}")
    L.append(
        "  草稿/定稿 : 「七、AI」含「草稿 / 待人审」或文件头 "
        "<!-- dailylumen:llm-pending-review --> 时，"
        "ingest 默认跳过；人审后 "
        "python -m review_tool llm-finalize <日> --write。"
        "收件箱归档：llm-day --archive-inbox 或 inbox-archive。"
        "可选目录 local/每日复盘/草稿箱/（永不扫描）"
    )

    L.append("")
    L.append("[数据库]")
    v_ok = result["schema_version"] == result["schema_expected"]
    if v_ok:
        L.append(f"  schema 版本 : {result['schema_version']} {ok}")
    else:
        L.append(f"  schema 版本 : {result['schema_version']}"
                 f" {warn} 期望 {result['schema_expected']}")
    L.append(f"  完整性检查  : {result['integrity']}")
    L.append(f"  复盘记录    : {result['rows']} 条")
    L.append(f"  打卡记录    : {result['tracks']} 条")

    L.append("")
    L.append("[新鲜度]")
    stale = result["stale_days"]
    if stale is None:
        L.append(f"  {warn} 库中没有任何记录")
    else:
        flag = ok if stale <= 1 else f"{warn} 已有 {stale} 天未补录"
        L.append(f"  最新复盘    : {result['latest_date']}（距今 {stale} 天）{flag}")
        # 新鲜度是**建议性**的：CI 里历史库必然「过期」，但数据本身没问题，
        # 故不让它影响结论/退出码（与 is_healthy 保持一致）。

    L.append("")
    L.append("[历史断更]")
    gaps = result.get("history_gaps") or []
    if gaps:
        total_missing = sum(g["missing"] for g in gaps)
        L.append(f"  {warn} 共 {len(gaps)} 处断更 / 共缺 {total_missing} 天"
                 "（建议性，不影响数据健康）:")
        for g in gaps:
            L.append(f"    - {g['prev']} → {g['next']}（缺 {g['missing']} 天）")
    else:
        L.append(f"  {ok} 相邻入库日连续，无历史空洞")

    L.append("")
    L.append("[文件 <-> 数据库对账]")
    if result["not_ingested"]:
        L.append(f"  {warn} 有 md 但未入库 ({len(result['not_ingested'])} 天): "
                 + ", ".join(result["not_ingested"][:8]))
        L.append("     → 运行 python -m review_tool ingest")
    if result["orphan_in_db"]:
        L.append(f"  {warn} 库中有记录但找不到源文件 ({len(result['orphan_in_db'])} 天): "
                 + ", ".join(result["orphan_in_db"][:8]))
    if not result["not_ingested"] and not result["orphan_in_db"]:
        L.append(f"  {ok} md 与数据库日期集合完全一致")

    if result["archive_only"]:
        L.append("")
        L.append("[旧格式归档]")
        L.append(f"  {len(result['archive_only'])} 天的数据源只在「历史源复盘」（语雀原始格式）: "
                 + ", ".join(result["archive_only"][:8]))
        L.append("     → 建议升级为标准格式：")
        L.append("       python -m review_tool import-history --src local/每日复盘/历史源复盘")

    L.append("")
    L.append("[数据完整度]")
    pct = result["completeness"] * 100
    L.append(f"  核心字段完整度: {pct:.1f}%")
    if result["missing_fields"]:
        L.append("  缺失 TOP（字段×天数）:")
        for col, n in result["missing_fields"][:8]:
            L.append(f"    - {col:16s} {n} 天")
    else:
        L.append(f"  {ok} 无缺失")

    L.append("")
    L.append("[打卡归一化]")
    if result["unnormalized_tracks"]:
        L.append(f"  {warn} 有 {len(result['unnormalized_tracks'])} 类未收敛到规范项:")
        for key, n in result["unnormalized_tracks"][:8]:
            L.append(f"    - {key} × {n}")
        L.append("     → 在 config.PERSONAL_ITEMS 中补 alias 后重跑 ingest")
    else:
        L.append(f"  {ok} 全部打卡已归一化到规范项")

    L.append("")
    L.append("[运动时长来源]")
    es = result["exercise_sources"]
    L.append(f"  填报 {es['recorded']} 天｜描述折算 {es['derived']} 天"
             f"｜训练日未记录按 0 计 {es.get('zero', 0)} 天｜未记录 {es['missing']} 天")
    if es.get("zero"):
        L.append("     · 训练日未记录按 0 计（v1.3.2 口径）：没填即没练，计入未达标")
    if es["derived"]:
        L.append("     · 折算规则见 config.BODYWEIGHT_MOVES：「三件事」里提到动作即自动计入")
        L.append("     · 想自己控制某天：在数据块填 `运动时长_min`（字段优先，不叠加）")

    L.append("")
    L.append("[训练日口径]")
    notes = result["training_day_drift"]
    missing = [(d, w) for d, w in notes if w == "缺失"]
    differ = [(d, w) for d, w in notes if w != "缺失"]
    if missing:
        L.append(f"  提示: {len(missing)} 天 training_day 缺失:")
        for d, why in missing[:8]:
            L.append(f"    - {d}: {why}")
    if differ:
        L.append(
            f"  提示: {len(differ)} 天与离线兜底不同（非故障）:"
        )
        for d, why in differ[:8]:
            L.append(f"    - {d}: {why}")
    if not missing and not differ:
        L.append(f"  {ok} training_day 均已填写，且与离线兜底一致")

    L.append("")
    L.append("[分数一致性]")
    drift = result.get("score_drift") or []
    if drift:
        L.append(f"  {warn} {len(drift)} 处库值与「按字段重算」不符"
                 "（手填覆盖 / 规则变更后未重算）:")
        for it in drift[:8]:
            L.append(f"    - {it['date']} {it['dim']}: "
                     f"库 {it['stored']} → 重算 {it['recomputed']}")
        if len(drift) > 8:
            L.append(f"    … 其余 {len(drift) - 8} 处省略")
        L.append("     → 以字段为准时一键收口：")
        L.append("       python -m review_tool finalize --apply")
        L.append("       （或指定日：python -m review_tool finalize --date D --apply）")
    else:
        L.append(f"  {ok} 库中四维 / 系统分与字段重算完全一致")

    L.append("")
    L.append("[打卡对账]")
    stale = result.get("stale_tracks") or []
    if stale:
        by_key: dict[str, int] = {}
        for it in stale:
            by_key[it["track_key"]] = by_key.get(it["track_key"], 0) + 1
        detail = "、".join(f"{k}×{n}" for k, n in
                           sorted(by_key.items(), key=lambda x: -x[1])[:6])
        L.append(f"  {warn} {len(stale)} 条打卡在源 md 中找不到对应文本（陈旧/重复）: {detail}")
        L.append("     · 会让同一剂量被重复计入依从率")
        L.append("     → 以源 md 为准清理: python -m review_tool ingest --prune-tracks")
    else:
        L.append(f"  {ok} 每条打卡都能在源 md 找到对应勾选")

    L.append("")
    L.append("[打卡依从率]")
    cliff = result.get("track_adherence_cliff")
    if not cliff:
        L.append(f"  {ok} 近周与基线窗口尚无足够打卡行，跳过骤降检测")
    elif cliff["triggered"]:
        L.append(
            f"  {warn} 近 {cliff['recent_days']} 日完成率 "
            f"{cliff['recent_rate'] * 100:.1f}% "
            f"（{cliff['recent_done']}/{cliff['recent_n']}）"
            f"相对此前 {cliff['baseline_days']} 日 "
            f"{cliff['baseline_rate'] * 100:.1f}% "
            f"（{cliff['baseline_done']}/{cliff['baseline_n']}）"
            f"骤降 {cliff['delta'] * 100:.1f}pp"
            f"（阈值 ≥{cliff['drop'] * 100:.0f}pp；建议性，不影响数据健康）"
        )
        L.append(
            f"     · 窗口: {cliff['recent_start']}..{cliff['recent_end']}"
            f" vs {cliff['baseline_start']}..{cliff['baseline_end']}"
        )
        L.append("     · 打卡权威在源 md「一、日常打卡」；未勾选勿批量改历史")
    else:
        L.append(
            f"  {ok} 近 {cliff['recent_days']} 日完成率 "
            f"{cliff['recent_rate'] * 100:.1f}% "
            f"相对基线 {cliff['baseline_rate'] * 100:.1f}% "
            f"（降幅 {cliff['delta'] * 100:.1f}pp，未达阈值）"
        )

    L.append("")
    L.append("[承诺覆盖]")
    pc = result.get("promise_coverage") or {}
    declined_days = pc.get("declined_days") or 0
    if not pc.get("reviewed"):
        L.append(f"  {ok} 近 {pc.get('days', 30)} 天没有入库复盘，跳过")
    elif not pc.get("with_promises") and not declined_days:
        L.append(
            f"  {warn} 近 {pc['days']} 天有 {pc['reviewed']} 天复盘，"
            "但一条改进点 / 明日 Top 3 都没写（建议性，不影响数据健康）"
        )
        L.append("     · 想让它可核对，写成 `脂肪≤70g`、`23:30 前`、`60min` 这种形式")
        L.append("     · 今天确实不想设？写 `- 今天不设` —— 那是决定，不是欠账")
    else:
        line = (
            f"  {ok} 近 {pc['days']} 天有 {pc['reviewed']} 天复盘，"
            f"{pc['with_promises']} 天写了承诺"
            f"（改进点 {pc['improvement']} / 明日 Top 3 {pc['plan']}）"
        )
        if declined_days:
            line += f" · {declined_days} 天明写「今天不设」"
        L.append(line)
        if declined_days and declined_days == pc["reviewed"] - pc.get("missing", 0):
            L.append(
                f"     · {warn} 这段时间**每天都是「今天不设」** —— "
                "这个仪式对当前生活没有抓手，比留白更值得看一眼"
            )
        if pc.get("missing"):
            L.append(
                f"     · 另 {pc['missing']} 天**空着**（写「空 / 忘记了」也算空着）；"
                "想核对就写具体数字，不想设就写「今天不设」"
            )
            L.append("     · 对账口径见 `python -m review_tool promises`")

    L.append("")
    L.append("[体征]")
    body = result.get("body") or {}
    if not body.get("count"):
        L.append(
            f"  {ok} 尚无体征记录（建议性；可填 体重_kg；"
            "体脂率无设备可跳过，勿伪造）"
        )
    else:
        stale_b = body.get("stale_days")
        latest_b = body.get("latest_date")
        if stale_b is None:
            L.append(f"  {warn} 有体征行但无最新日期")
        elif stale_b <= 7:
            L.append(f"  {ok} 最新体征 {latest_b}（距今 {stale_b} 天）"
                     f" · 共 {body['count']} 条")
        else:
            L.append(f"  {warn} 最新体征 {latest_b}（距今 {stale_b} 天）"
                     f" · 共 {body['count']} 条"
                     "（建议性，不影响数据健康）")
        spikes = body.get("spikes") or []
        thr = body.get("spike_threshold", WEEK_SPIKE_KG)
        if spikes:
            L.append(f"  {warn} {len(spikes)} 处体重单周波动"
                     f" ≥{thr}kg（建议性，不影响数据健康）:")
            for sp in spikes[:5]:
                ctx = (sp.get("context") or {}).get("note") or ""
                extra = f"；{ctx}" if ctx else ""
                L.append(f"    - {sp['prev']} → {sp['next']}"
                         f"（{sp['span_days']} 天）{sp['delta']:+.2f} kg{extra}")
            if len(spikes) > 5:
                L.append(f"    … 其余 {len(spikes) - 5} 处省略")

    L.append("")
    L.append("[习惯隔离 R3]")
    overlap = result.get("habit_track_overlap") or []
    if overlap:
        L.append(
            f"  {crit} habit_key ∩ item_key 有交集（禁止合并）: "
            + "、".join(overlap)
        )
        L.append("     → 检查 config.HABITS / PERSONAL_ITEMS，清理误写入的行")
    else:
        L.append(f"  {ok} habit_logs 与 personal_tracks 的 key 无交集")

    L.append("")
    L.append("[习惯断更]")
    hg = result.get("habit_gaps") or {}
    gaps = hg.get("gaps") or []
    if hg.get("empty"):
        L.append(f"  {ok} 尚无习惯日志（建议性；跑 `clickup --with-habits` "
                 "或 `habits --sync` 同步后生效）")
    elif not gaps:
        L.append(f"  {ok} 无触发 alert_days 的习惯断更"
                 f"（锚点 {hg.get('as_of') or '—'}；建议性）")
    else:
        L.append(
            f"  {warn} {len(gaps)} 项习惯断更"
            f"（锚点 {hg.get('as_of')}；建议性，不影响数据健康）:"
        )
        for g in gaps[:6]:
            L.append(
                f"    - {g['habit_key']}（{g.get('label', '')}）"
                f"连续 {g['gap_days']} 天未完成（阈值 {g['alert_days']}）"
            )
        if len(gaps) > 6:
            L.append(f"    … 其余 {len(gaps) - 6} 项省略")

    L.append("")
    L.append("[习惯鲜度]")
    hf = result.get("habit_freshness") or {}
    if hf.get("empty"):
        L.append(f"  {warn} habit_logs 为空或无最新日（建议性）→ "
                 "`habits --sync` 或区间回填 "
                 "`habits --sync YYYY-MM-DD YYYY-MM-DD`")
    elif hf.get("stale"):
        L.append(
            f"  {warn} habit_logs 最新 {hf.get('habit_latest')} 落后复盘最新 "
            f"{hf.get('review_latest')} 共 {hf.get('lag')} 天"
            f"（阈值 ≥{hf.get('threshold')}；建议性）"
        )
        L.append("     → 区间回填: python -m review_tool habits --sync "
                 f"{hf.get('habit_latest')} {hf.get('review_latest')}")
    else:
        L.append(
            f"  {ok} habit_logs 最新 {hf.get('habit_latest') or '—'} "
            f"与复盘最新 {hf.get('review_latest') or '—'} 对齐"
            f"（落后 {hf.get('lag') if hf.get('lag') is not None else '—'} 天"
            f" < {hf.get('threshold')}；建议性）"
        )

    if result["inbox_files"]:
        L.append("")
        pend, done = result["inbox_pending"], result["inbox_consumed"]
        if pend:
            L.append(f"{warn} [收件箱] {len(pend)} 个待处理素材"
                     f"（共 {result['inbox_files']} 个，已消化 {done}）")
            for name in pend[:6]:
                L.append(f"    - {name}")
            if len(pend) > 6:
                L.append(f"    … 其余 {len(pend) - 6} 项省略")
        else:
            L.append(f"[收件箱] {result['inbox_files']} 个素材均已消化"
                     "（对应日期已入库，原文按规约留档）")

    fuse = result.get("fuse")
    if fuse and fuse.get("as_of"):
        L.append("")
        L.append("[熔断检测]")
        if fuse["absolute"]:
            for it in fuse["absolute"]:
                flag = crit if not it["long_run"] else warn
                tail = " · 长期低位" if it["long_run"] else ""
                base = f"，基线 {it['baseline']}" if it.get("baseline") is not None else ""
                L.append(f"  {flag} {it['label']}：连续 {it['run']} 天 < {fuse['threshold']}"
                         f"且低于基线（自 {it['since']} 起{base}）{tail}")
            long_runs = [it["label"] for it in fuse["absolute"] if it["long_run"]]
            if long_runs:
                L.append(f"     · {'、'.join(long_runs)} 已连续超过 "
                         f"{FUSE_RULES['long_run_days']} 天，绝对阈值失去分辨力"
                         " → 看下面的相对基线")
        else:
            L.append(f"  {ok} 无维度触发熔断")
        moved = [d for d in fuse.get("drift", []) if d["moved"]]
        if moved:
            L.append(f"  [相对基线] 近 {FUSE_RULES['recent_days']} 日 vs 之前 "
                     f"{FUSE_RULES['baseline_days']} 日，变化明显的维度:")
            for d in moved:
                arrow = m["up"] if d["delta"] > 0 else m["down"]
                L.append(f"     {d['label']} {d['baseline']} → {d['recent']}  "
                         f"{arrow} {d['delta']:+.2f}")
        elif fuse.get("drift"):
            L.append("  [相对基线] 各维度均无明显漂移")
        L.append("     → 详情: python -m review_tool fuse")

    L.append("")
    L.append("[独立指标]")
    ind = result.get("independent") or {}
    any_alert = False
    w = ind.get("weight")
    if w:
        any_alert = True
        L.append(f"  {warn} 体重：{w.get('note')}（{w.get('date')}；建议性）")
    else:
        L.append(f"  {ok} 体重：目标带内或样本不足（建议性）")
    if ind.get("habit_stale"):
        any_alert = True
        hf = ind.get("habit_freshness") or {}
        if hf.get("empty"):
            L.append(f"  {warn} 习惯：habit_logs 空/未同步（建议性）")
        else:
            L.append(
                f"  {warn} 习惯：鲜度落后 {hf.get('lag')} 天"
                f"（{hf.get('habit_latest')} → 复盘 {hf.get('review_latest')}；建议性）"
            )
    else:
        L.append(f"  {ok} 习惯：鲜度对齐（建议性）")
    ta = ind.get("training_absence") or {}
    if ta.get("alert"):
        any_alert = True
        days = ta.get("days") or []
        span = f"{days[0]}…{days[-1]}" if days else "—"
        L.append(
            f"  {warn} 训练：连续缺席 {ta.get('streak')} 天"
            f"（{span}；阈值 ≥{ta.get('threshold')}；建议性）"
        )
    else:
        L.append(
            f"  {ok} 训练：无连续缺席告警"
            f"（streak {ta.get('streak', 0)}；建议性）"
        )
    if not any_alert:
        L.append("  （独立指标均未触发；不参与 fuse / is_healthy）")

    L.append("")
    L.append("[今日能否收工]")
    ready = result.get("day_ready") or {}
    from .day_close import render_day_ready_line

    if ready:
        mark = {
            "green": ok,
            "yellow": warn,
            "red": crit,
        }.get(ready.get("light"), warn)
        L.append(f"  {mark} {render_day_ready_line(ready)}")
        L.append(
            f"  对象日: {ready.get('day')}；"
            f"定稿={'否' if ready.get('pending_draft') else '是'}；"
            f"入库={'是' if ready.get('ingested') else '否'}；"
            f"收件箱待归档={'是' if ready.get('inbox_pending') else '否'}"
        )
        L.append(
            "  健康叙事关注: 饮食 + 睡眠 + 运动"
            "（体重按周记、体脂可选，缺测不拉红）"
        )
    else:
        L.append(f"  {warn} （无 day_ready）")

    L.append("")
    L.append("-" * 52)
    # 结论与退出码共用 is_healthy —— 只有一套口径，不会出现「结论说有问题、退出码说没问题」
    L.append("结论: " + (f"{ok} 数据健康" if is_healthy(result)
                        else f"{warn} 存在待处理项，见上方标记"))
    return "\n".join(L)


def is_healthy(result: dict) -> bool:
    """是否为「健康」状态（用于退出码 / CI）—— 也是渲染结论的**唯一口径**。

    以下都不算故障，只在报告里提示：

    - ``training_day`` 与星期约定不符：可能只是临时调整训练日，属合理的个人差异；
    - 新鲜度（距上次复盘超过 1 天）：属「该补录了」的建议，CI 里历史库必然过期；
    - 历史断更（相邻入库日空洞）：属可见性提示，不代表库坏了；
    - 分数一致性 / 打卡对账 / 熔断 / 打卡依从率骤降 / 体征 / 习惯断更 / 习惯鲜度：
      手填覆盖合法、陈旧打卡由 ``--prune-tracks`` 处理、熔断与依从率与体征与习惯
      属「人生指标」告警，都不代表数据本身坏了。

    真正算故障的是：库损坏、schema 版本不符、md 与库的日期集合对不上、库里一条记录
    都没有、``habit_logs`` 与 ``personal_tracks`` 的 key 交叉（R3）。
    """
    return (
        result["integrity"] == "ok"
        and result["schema_version"] == result["schema_expected"]
        and result["rows"] > 0
        and not result["not_ingested"]
        and not result["orphan_in_db"]
        and not (result.get("habit_track_overlap") or [])
    )


def summarize(result: dict) -> dict:
    """把 ``diagnose`` 结果收成 Web 卡片列表（R1：状态口径复用 ``is_healthy`` / ``render``）。

    返回 ``{healthy, conclusion, items:[{id,title,status,count,summary,advice,affects_health}]}``。
    ``status`` ∈ ``ok|warn|crit``；影响健康的分项与 ``is_healthy`` 六闸完全对齐。
    """
    healthy = is_healthy(result)
    items: list[dict] = []

    def _add(item_id: str, title: str, status: str, *, count=None,
             summary: str = "", advice: str | None = None,
             affects_health: bool = False) -> None:
        items.append({
            "id": item_id,
            "title": title,
            "status": status,
            "count": count,
            "summary": summary,
            "advice": advice,
            "affects_health": affects_health,
        })

    # ---- 影响 is_healthy 的六闸 ----
    integ_ok = result["integrity"] == "ok"
    _add(
        "integrity", "库完整性",
        "ok" if integ_ok else "crit",
        summary=str(result["integrity"]),
        advice=None if integ_ok else "库损坏，先备份再排查",
        affects_health=True,
    )
    schema_ok = result["schema_version"] == result["schema_expected"]
    _add(
        "schema", "schema 版本",
        "ok" if schema_ok else "crit",
        count=result["schema_version"],
        summary=(
            f"v{result['schema_version']}"
            if schema_ok
            else f"v{result['schema_version']}（期望 v{result['schema_expected']}）"
        ),
        advice=None if schema_ok else "跑迁移 / 核对 SCHEMA_VERSION",
        affects_health=True,
    )
    rows_ok = result["rows"] > 0
    _add(
        "rows", "复盘记录",
        "ok" if rows_ok else "crit",
        count=result["rows"],
        summary=f"{result['rows']} 条",
        advice=None if rows_ok else "库为空：先 ingest 标准复盘 md",
        affects_health=True,
    )
    not_ing = result.get("not_ingested") or []
    _add(
        "not_ingested", "md 未入库",
        "ok" if not not_ing else "warn",
        count=len(not_ing),
        summary=("无" if not not_ing
                 else f"{len(not_ing)} 天有 md 未入库"),
        advice=None if not not_ing else "python -m review_tool ingest",
        affects_health=True,
    )
    orphans = result.get("orphan_in_db") or []
    _add(
        "orphan_in_db", "库孤儿记录",
        "ok" if not orphans else "warn",
        count=len(orphans),
        summary=("无" if not orphans
                 else f"{len(orphans)} 天在库但找不到源 md"),
        advice=None if not orphans else "核对源文件或清理孤儿行",
        affects_health=True,
    )
    overlap = result.get("habit_track_overlap") or []
    _add(
        "habit_track_overlap", "习惯隔离 R3",
        "ok" if not overlap else "crit",
        count=len(overlap),
        summary=("habit_logs ∩ personal_tracks 无交集"
                 if not overlap
                 else "、".join(overlap)),
        advice=None if not overlap else "检查 HABITS / PERSONAL_ITEMS，清理误写入",
        affects_health=True,
    )

    # ---- 建议性分项（与 render 结论标签对齐，不进 is_healthy）----
    stale = result.get("stale_days")
    if stale is None:
        _add("freshness", "新鲜度", "warn",
             summary="库中无最新复盘日", advice="补录或 ingest")
    else:
        _add("freshness", "新鲜度",
             "ok" if stale <= 1 else "warn",
             count=stale,
             summary=f"最新 {result.get('latest_date')}（距今 {stale} 天）",
             advice=None if stale <= 1 else "建议补录最近复盘")

    gaps = result.get("history_gaps") or []
    gap_days = sum(g.get("missing", 0) for g in gaps)
    _add("history_gaps", "历史断更",
         "ok" if not gaps else "warn",
         count=len(gaps),
         summary=("相邻入库日连续"
                  if not gaps
                  else f"{len(gaps)} 处断更 / 缺 {gap_days} 天"),
         advice=None if not gaps else "建议性提示，不代表库坏了")

    miss = result.get("missing_fields") or []
    pct = round((result.get("completeness") or 0) * 100, 1)
    _add("completeness", "数据完整度",
         "ok" if not miss else "warn",
         count=len(miss),
         summary=f"核心字段 {pct}%",
         advice=None if not miss else "补齐缺失字段后重新 ingest")

    drift = result.get("score_drift") or []
    _add("score_drift", "分数一致性",
         "ok" if not drift else "warn",
         count=len(drift),
         summary=("库分与字段重算一致"
                  if not drift
                  else f"{len(drift)} 处不一致"),
         advice=None if not drift else "python -m review_tool finalize --apply")

    stale_tr = result.get("stale_tracks") or []
    _add("stale_tracks", "打卡对账",
         "ok" if not stale_tr else "warn",
         count=len(stale_tr),
         summary=("打卡均可在源 md 找到"
                  if not stale_tr
                  else f"{len(stale_tr)} 条陈旧/重复"),
         advice=None if not stale_tr else "ingest --prune-tracks")

    cliff = result.get("track_adherence_cliff")
    if not cliff:
        _add("track_adherence", "打卡依从率", "ok",
             summary="窗口样本不足，跳过骤降检测")
    elif cliff.get("triggered"):
        _add("track_adherence", "打卡依从率", "warn",
             summary=(
                 f"近 {cliff['recent_days']} 日 "
                 f"{cliff['recent_rate'] * 100:.1f}% "
                 f"相对基线骤降 {cliff['delta'] * 100:.1f}pp"
             ),
             advice="建议性；打卡权威在源 md")
    else:
        _add("track_adherence", "打卡依从率", "ok",
             summary=(
                 f"近 {cliff['recent_days']} 日 "
                 f"{cliff['recent_rate'] * 100:.1f}%（未达骤降阈值）"
             ))

    pend = result.get("inbox_pending") or []
    if result.get("inbox_files"):
        _add("inbox", "收件箱",
             "ok" if not pend else "warn",
             count=len(pend),
             summary=(
                 f"共 {result['inbox_files']} 个，"
                 + ("均已消化" if not pend else f"待处理 {len(pend)}")
             ),
             advice=None if not pend else "整理素材 → 草稿/定稿 → ingest → 归档")

    # D3：习惯鲜度（建议性；diagnose 已算 habit_freshness，此处只透出，不进 is_healthy）
    hf = result.get("habit_freshness") or {}
    if hf.get("empty"):
        _add(
            "habit_freshness", "习惯鲜度",
            "warn",
            summary="habit_logs 为空或无最新日（建议性）",
            advice="生活管家 · 习惯 → 预览同步；或 CLI `habits --sync`",
            affects_health=False,
        )
    elif hf.get("stale"):
        _add(
            "habit_freshness", "习惯鲜度",
            "warn",
            count=hf.get("lag"),
            summary=(
                f"habit_logs 最新 {hf.get('habit_latest')} 落后复盘最新 "
                f"{hf.get('review_latest')} 共 {hf.get('lag')} 天"
                f"（阈值 ≥{hf.get('threshold')}；建议性）"
            ),
            advice=(
                "生活管家 · 习惯 → 预览同步；区间回填："
                f"`habits --sync {hf.get('habit_latest')} {hf.get('review_latest')}`"
            ),
            affects_health=False,
        )
    else:
        _add(
            "habit_freshness", "习惯鲜度",
            "ok",
            count=hf.get("lag"),
            summary=(
                f"habit_logs 最新 {hf.get('habit_latest') or '—'} "
                f"与复盘最新 {hf.get('review_latest') or '—'} 对齐"
                f"（落后 {hf.get('lag') if hf.get('lag') is not None else '—'} 天"
                f" < {hf.get('threshold')}；建议性）"
            ),
            affects_health=False,
        )

    fuse = result.get("fuse") or {}
    abs_f = fuse.get("absolute") or []
    if fuse.get("as_of"):
        if not abs_f:
            _add("fuse", "熔断检测", "ok", summary="无维度触发熔断",
                 advice="详情: python -m review_tool fuse")
        else:
            active = [it for it in abs_f if not it.get("long_run")]
            _add("fuse", "熔断检测",
                 "crit" if active else "warn",
                 count=len(abs_f),
                 summary=f"{len(abs_f)} 维触发（长期低位不算绝对熔断态）",
                 advice="详情: python -m review_tool fuse")

    ready = result.get("day_ready") or {}
    if ready:
        light = ready.get("light") or "yellow"
        status = {"green": "ok", "yellow": "warn", "red": "crit"}.get(light, "warn")
        from .day_close import render_day_ready_line
        _add("day_ready", "今日能否收工", status,
             summary=render_day_ready_line(ready),
             advice=f"对象日 {ready.get('day')}")

    return {
        "healthy": healthy,
        "conclusion": "数据健康" if healthy else "存在待处理项，见上方标记",
        "items": items,
    }


def main(argv: list[str] | None = None) -> int:
    import json

    args = list(sys.argv[1:] if argv is None else argv)
    as_json = False
    brief = False
    day_opt: str | None = None
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--json":
            as_json = True
            i += 1
        elif a == "--brief":
            brief = True
            i += 1
        elif a == "--date":
            if i + 1 >= len(args):
                print("doctor: --date 需要 YYYY-MM-DD", file=sys.stderr)
                return 2
            day_opt = args[i + 1]
            i += 2
        else:
            print(f"doctor: 未知参数: {a}", file=sys.stderr)
            return 2

    result = diagnose(today=day_opt)
    if as_json:
        print(json.dumps(summarize(result), ensure_ascii=False, indent=2))
        return 0 if is_healthy(result) else 1

    from .day_close import close_summary_for_doctor

    summary, ready_line = close_summary_for_doctor(result)
    if brief:
        card = summarize(result)
        print(f"DailyLumen 体检速览: {'✓ ' if card['healthy'] else '! '}{card['conclusion']}")
        for it in card["items"]:
            if it["status"] != "ok":
                mark = "✗" if it["status"] == "crit" else "!"
                print(f"  [{mark}] {it['title']}: {it['summary']}")
        print("")
        print("[收工摘要]")
        print(summary)
        print(ready_line)
        return 0 if card["healthy"] else 1

    print(render(result))
    print("")
    print("[收工摘要]")
    print(summary)
    print(ready_line)
    return 0 if is_healthy(result) else 1


if __name__ == "__main__":
    raise SystemExit(main())

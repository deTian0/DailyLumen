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

        # P4.8：近 14 天客观指标来源 / 缺失日（建议性）
        from .data_completeness import assess_data_completeness

        result["data_completeness"] = assess_data_completeness(
            conn, today=today, days=14,
        )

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

        # B3：数据一致性检查（孤儿记录 / 重复键 / 日期断档 / 评分漂移，带严重级别与修复命令）
        from .doctor_consistency import check_consistency

        result["consistency"] = check_consistency(
            conn,
            history_gaps=result["history_gaps"],
            score_drift_items=result["score_drift"],
        )

        # B4：Markdown ↔ 数据库差异检测（只读，不自动覆盖）
        from .md_drift import detect_md_db_drift

        result["md_db_drift"] = detect_md_db_drift(conn, input_dir)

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

        # C2：承诺连续未兑现闭环提醒（建议性；可被忽略并持久化）
        from .promise_alerts import detect_promise_miss_streaks

        result["promise_miss_streaks"] = detect_promise_miss_streaks(conn)

        # C4：体重/训练量/完成率 28 天滚动基线异常检测（建议性，含误报抑制）
        from .anomalies import collect_anomalies

        result["anomalies"] = collect_anomalies(conn, as_of=latest or today)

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
        # Phase B1：财务数据健康（建议性；不影响 is_healthy 与 fuse rc）
        result["finance_health"] = finance_health_status(conn, today=today)
    finally:
        if owns_conn:
            conn.close()
    return result


def finance_health_status(conn, *, today: str) -> dict:
    """财务健康守卫（建议性）：导入鲜度 / 余额快照 / 近 30 天完整度。"""
    tables = {
        r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )
    }
    if "fin_transactions" not in tables:
        return {"available": False}

    today_d = _date.fromisoformat(today)

    # 1. 导入鲜度（> 35 天）
    import_days_ago = None
    last_imported_at = None
    if "import_log" in tables:
        row = conn.execute(
            "SELECT MAX(imported_at) FROM import_log WHERE importer='suishouji_xlsx'"
        ).fetchone()
        if row and row[0]:
            last_imported_at = str(row[0])[:10]
            try:
                import_days_ago = (today_d - _date.fromisoformat(last_imported_at)).days
            except ValueError:
                import_days_ago = None
    import_stale = import_days_ago is not None and import_days_ago > 35

    # 2. 最新完整月是否缺少余额快照
    prev_m_d = today_d.replace(day=1) - timedelta(days=1)
    last_complete_month = prev_m_d.strftime("%Y-%m")
    snapshot_missing = False
    if "fin_balance_snapshots" in tables:
        row = conn.execute(
            "SELECT COUNT(*) FROM fin_balance_snapshots WHERE month=?",
            (last_complete_month,),
        ).fetchone()
        snapshot_missing = (int(row[0] or 0) if row else 0) == 0

    # 3. 近 30 天有流水天数占比（< 70%）
    start_30 = (today_d - timedelta(days=29)).isoformat()
    row = conn.execute(
        "SELECT COUNT(DISTINCT date) FROM fin_transactions WHERE date >= ? AND date <= ?",
        (start_30, today),
    ).fetchone()
    active_days_30 = int(row[0] or 0) if row else 0
    completeness_pct = round(active_days_30 / 30.0 * 100.0, 1)
    completeness_low = active_days_30 > 0 and completeness_pct < 70.0

    return {
        "available": True,
        "last_imported_at": last_imported_at,
        "import_days_ago": import_days_ago,
        "import_stale": import_stale,
        "last_complete_month": last_complete_month,
        "snapshot_missing": snapshot_missing,
        "active_days_30": active_days_30,
        "completeness_pct_30": completeness_pct,
        "completeness_low": completeness_low,
    }


from .doctor_render import (  # noqa: E402, F401
    _encoding_supports,
    is_healthy,
    marks_for_encoding,
    render,
    summarize,
)


def main(argv: list[str] | None = None) -> int:
    import json

    args = list(sys.argv[1:] if argv is None else argv)
    as_json = False
    brief = False
    do_fix = False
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
        elif a == "--fix":
            do_fix = True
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

    if do_fix:
        from ..config import DB_PATH as _DB_PATH
        from ..storage.db import open_db
        from .doctor_consistency import apply_safe_fixes

        with open_db(_DB_PATH, init=True) as conn:
            res_fix = apply_safe_fixes(conn, db_path=_DB_PATH)
        if res_fix["backup_path"]:
            print(f"[backup] {res_fix['backup_path']}")
        if res_fix["total_deleted"]:
            print(f"[fix] 已安全清理 {res_fix['total_deleted']} 条孤儿记录:")
            for item in res_fix["fixed"]:
                print(f"  - {item['table']}: 删除 {item['deleted']} 条")
        else:
            print("[fix] 无可自动修复的孤儿记录。")
        result = diagnose(today=day_opt)
        remaining = [c for c in (result.get("consistency") or []) if not c["auto_fixable"]]
        if remaining:
            print("[提示] 以下项需人工确认，未自动修改:")
            for c in remaining:
                print(f"  - [{c['severity']}] {c['title']}（{c['count']}）→ `{c['fix_cmd']}`")
        return 0 if is_healthy(result) else 1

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
        dc = result.get("data_completeness") or {}
        if dc.get("brief_line"):
            print(f"  {dc['brief_line']}")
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

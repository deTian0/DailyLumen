"""跨维关联统计：睡眠 / 训练 / 体重 / 热量 / 学习的联合观察。

用法:
    python -m review_tool correlate
    python -m review_tool correlate --json
    python -m review_tool correlate --min-samples 10

设计（M15 / v1.19.0）
-------------------
- 相关系数由本模块脚本计算（Pearson），⛔ 不许手写数字进文案。
- 样本 < ``MIN_SAMPLES``（默认 10）时只输出「观察」，
  文案含「样本不足，仅作观察」，**不输出数字结论**（无 r / 强度档）。
- 相关 ≠ 因果：文案一律陈述相关性，不下因果判断。
- 数据复用既有表字段（R1）；不改四维、不碰 schema。
"""
from __future__ import annotations

import json
import math
import sys
from datetime import datetime, timedelta

from ..storage.db import init_db, load_body_metrics

# 样本门槛：低于此值只输出观察，不输出相关系数结论
MIN_SAMPLES = 10
# 滞后相关（C3）默认样本门槛（<21 天明确标注「数据不足」）
LAG_MIN_SAMPLES = 21
MAX_ALLOWED_LAG = 3

# (左键, 右键, 显示名) —— 键对应 collect 里对齐后的列
PAIRS: tuple[tuple[str, str, str], ...] = (
    ("sleep_h", "exercise_min", "睡眠 ↔ 训练量"),
    ("sleep_h", "learn_h", "睡眠 ↔ 学习投入"),
    ("sleep_h", "deepwork_h", "睡眠 ↔ 深度工作"),
    ("sleep_h", "system_score", "睡眠 ↔ 系统分"),
    ("phone_h", "sleep_h", "手机屏幕 ↔ 睡眠"),
    ("deep_sleep_pct", "sleep_quality", "深睡占比 ↔ 睡眠质量"),
    ("bedtime", "sleep_quality", "入睡时间 ↔ 睡眠质量"),
    ("exercise_min", "weight_kg", "训练量 ↔ 体重"),
    ("diet_kcal", "weight_kg", "热量 ↔ 体重"),
    ("diet_kcal", "exercise_min", "热量 ↔ 训练量"),
    ("learn_h", "exercise_min", "学习投入 ↔ 训练量"),
)


def pearson(xs: list[float], ys: list[float]) -> float | None:
    """Pearson 积矩相关系数；样本 < 2 或方差为 0 时返回 None。"""
    n = len(xs)
    if n < 2 or n != len(ys):
        return None
    mx = sum(xs) / n
    my = sum(ys) / n
    num = 0.0
    dx2 = 0.0
    dy2 = 0.0
    for x, y in zip(xs, ys, strict=True):
        dx = x - mx
        dy = y - my
        num += dx * dy
        dx2 += dx * dx
        dy2 += dy * dy
    if dx2 <= 0.0 or dy2 <= 0.0:
        return None
    return num / math.sqrt(dx2 * dy2)


def strength_label(r: float | None) -> str | None:
    """相关强度档（仅陈述强度，不下因果）。``None`` 表示无法分档。"""
    if r is None:
        return None
    a = abs(r)
    if a < 0.2:
        return "很弱"
    if a < 0.4:
        return "弱"
    if a < 0.6:
        return "中等"
    if a < 0.8:
        return "较强"
    return "强"


def _aligned_series(conn, month: int | None = None) -> dict[str, dict[str, float | None]]:
    """按日对齐多维序列；键为日期。

    month（形如 202610）给定时只保留该月窗口（M27 深评用）。
    """
    cols = (
        "sleep_h", "exercise_min", "diet_kcal", "learn_h",
        "deepwork_h", "system_score", "phone_h", "deep_sleep_pct",
        "sleep_quality", "bedtime",
    )
    by_date: dict[str, dict[str, float | None]] = {}
    for r in conn.execute(
        f"SELECT date, {', '.join(cols)} FROM daily_reviews ORDER BY date"
    ):
        row_map: dict[str, float | None] = {
            c: (None if r[c] is None else float(r[c])) for c in cols
        }
        row_map["weight_kg"] = None
        by_date[r["date"]] = row_map
    for r in load_body_metrics(conn):
        d = r["date"]
        w = None if r["weight_kg"] is None else float(r["weight_kg"])
        if d not in by_date:
            row_map = dict.fromkeys(cols)
            row_map["weight_kg"] = w
            by_date[d] = row_map
        else:
            by_date[d]["weight_kg"] = w
    if month is not None:
        prefix = f"{month // 100:04d}-{month % 100:02d}-"
        by_date = {d: v for d, v in by_date.items() if d.startswith(prefix)}
    return by_date


def confidence_hint(r: float | None, n: int, *, min_samples: int = LAG_MIN_SAMPLES) -> str:
    """基于样本量与 |t| 给出置信度提示（仅陈述统计稳定性，不下因果结论）。"""
    if n < min_samples:
        return "数据不足"
    if r is None or n <= 2:
        return "无法评估"
    if abs(r) >= 1.0:
        return "高（近似完全共线，注意样本结构）"
    t_val = abs(r) * math.sqrt((n - 2) / max(1e-12, 1.0 - r * r))
    if t_val >= 2.8 and n >= 30:
        return "高（n≥30，统计较稳）"
    if t_val >= 2.0:
        return "中（初步显著，仍需更多样本）"
    return "低（波动区间宽，仅作参考）"


def _pair_samples(
    by_date: dict[str, dict[str, float | None]],
    left: str,
    right: str,
    *,
    lag: int = 0,
) -> tuple[list[float], list[float]]:
    xs: list[float] = []
    ys: list[float] = []
    for d in sorted(by_date):
        row_l = by_date[d]
        if lag == 0:
            row_r = row_l
        else:
            try:
                target_d = (datetime.strptime(d, "%Y-%m-%d") + timedelta(days=lag)).strftime("%Y-%m-%d")
            except ValueError:
                continue
            row_r = by_date.get(target_d)
            if row_r is None:
                continue
        a, b = row_l.get(left), row_r.get(right)
        if a is None or b is None:
            continue
        xs.append(a)
        ys.append(b)
    return xs, ys


def collect(
    conn,
    *,
    min_samples: int = MIN_SAMPLES,
    month: int | None = None,
    max_lag: int = 0,
    lag_min_samples: int = LAG_MIN_SAMPLES,
) -> dict:
    """汇聚跨维关联（结构化，供文本 / JSON 共用）。

    ``max_lag`` ∈ ``0..3`` 时额外计算滞后 1..max_lag 天关联（左指标在 d 日，右指标在 d+lag 日），
    样本不足 ``lag_min_samples``（默认 21 天）时显式标记「数据不足」。
    """
    max_lag = max(0, min(MAX_ALLOWED_LAG, int(max_lag)))
    by_date = _aligned_series(conn, month=month)
    pairs_out: list[dict] = []
    for left, right, label in PAIRS:
        xs, ys = _pair_samples(by_date, left, right, lag=0)
        n = len(xs)
        sufficient = n >= min_samples
        r_val = pearson(xs, ys) if sufficient else None
        entry: dict = {
            "left": left,
            "right": right,
            "label": label,
            "n": n,
            "sufficient": sufficient,
            "r": None if r_val is None else round(r_val, 3),
            "strength": strength_label(r_val) if sufficient else None,
            "confidence": confidence_hint(r_val, n, min_samples=min_samples),
        }
        if max_lag > 0:
            lags_out: list[dict] = []
            for lag in range(0, max_lag + 1):
                lx, ly = _pair_samples(by_date, left, right, lag=lag)
                ln = len(lx)
                lsuf = ln >= lag_min_samples
                lr = pearson(lx, ly) if lsuf else None
                lags_out.append({
                    "lag": lag,
                    "n": ln,
                    "sufficient": lsuf,
                    "r": None if lr is None else round(lr, 3),
                    "strength": strength_label(lr) if lsuf else None,
                    "confidence": confidence_hint(lr, ln, min_samples=lag_min_samples),
                    "status": "ok" if lsuf else "数据不足",
                })
            entry["lags"] = lags_out
        pairs_out.append(entry)

    phone_block: dict | None = None
    from .phone_structure import collect_phone_structure, last_n_days_span

    latest = conn.execute("SELECT MAX(date) FROM daily_reviews").fetchone()[0]
    if latest:
        start, end = last_n_days_span(str(latest), days=90)
        if month is not None:
            y, m = divmod(int(month), 100)
            start = f"{y:04d}-{m:02d}-01"
            end = f"{y:04d}-{m:02d}-31"
        phone_block = collect_phone_structure(
            conn, start, end, min_samples=min_samples,
        )

    return {
        "min_samples": min_samples,
        "lag_min_samples": lag_min_samples,
        "max_lag": max_lag,
        "date_count": len(by_date),
        "pairs": pairs_out,
        "phone_structure": phone_block,
        "disclaimer": "相关≠因果：以下仅陈述相关性，不下因果判断。",
    }


def render(data: dict) -> str:
    """人类可读文本。样本不足时不输出数字结论。"""
    L: list[str] = []
    L.append("=" * 52)
    L.append("DailyLumen 跨维关联")
    L.append("=" * 52)
    L.append("")
    L.append(f"  {data['disclaimer']}")
    L.append(f"  样本门槛: ≥ {data['min_samples']} 组才输出相关系数")
    L.append(f"  对齐日期: {data['date_count']} 天")
    L.append("")

    phone = data.get("phone_structure") or {}
    if phone.get("categories"):
        L.append("[手机使用结构]")
        for c in phone["categories"][:6]:
            L.append(
                f"  · {c['category']}: {c['minutes']} 分钟（{c['share_pct']}%）"
            )
        tops = phone.get("top_apps") or []
        if tops:
            L.append(
                "  Top: "
                + ", ".join(f"{a['app_name']} {a['minutes']}m" for a in tops[:5])
            )
        corr = phone.get("correlate_sleep") or {}
        if corr:
            if corr.get("sufficient"):
                L.append(
                    f"  {corr['label']}: n={corr['n']} r={corr['r']} "
                    f"（{corr.get('strength')}）"
                )
            else:
                L.append(
                    f"  {corr.get('label')}: n={corr.get('n', 0)} "
                    f"样本不足（门槛 {corr.get('min_samples')}），仅作观察"
                )
        L.append("")

    has_any = any(p["n"] > 0 for p in data["pairs"])
    for p in data["pairs"]:
        if has_any and p["n"] == 0:
            continue
        L.append(f"[{p['label']}]  n={p['n']}")
        if not p["sufficient"]:
            L.append("  样本不足，仅作观察（不输出数字结论）")
            L.append("  观察：配对天数尚少，待更多同日记录后再看相关性。")
        else:
            r = p["r"]
            if r is None:
                L.append("  相关系数无法计算（方差为 0 或退化）")
            else:
                strength = p["strength"] or "?"
                direction = "正" if r > 0 else ("负" if r < 0 else "零")
                L.append(
                    f"  相关系数 r={r:+.3f}（{direction}相关 · 强度 {strength} · 置信度: {p.get('confidence', '—')}）"
                )
                L.append(
                    "  陈述：两指标同日取值呈上述相关；"
                    "相关不等于因果，勿据此改训练/饮食处方。"
                )
        lags = p.get("lags") or []
        if lags:
            parts = []
            for lg in lags:
                if not lg["sufficient"]:
                    parts.append(f"lag+{lg['lag']}d: 数据不足(n={lg['n']})")
                elif lg["r"] is None:
                    parts.append(f"lag+{lg['lag']}d: —(n={lg['n']})")
                else:
                    parts.append(f"lag+{lg['lag']}d: r={lg['r']:+.3f}(n={lg['n']},{lg['confidence']})")
            L.append("  滞后相关(0–" + str(data.get("max_lag", 0)) + "天): " + " | ".join(parts))
        L.append("")

    return "\n".join(L).rstrip() + "\n"


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] in ("-h", "--help"):
        print(
            "用法: correlate [--json] [--min-samples N] [--month YYYYMM]\n"
            "  跨维关联（睡眠/深睡/屏幕/深度工作/训练/体重/热量/学习）；样本 < 10 仅观察。\n"
            "  相关≠因果。"
        )
        return 0
    as_json = False
    min_samples = MIN_SAMPLES
    month: int | None = None
    max_lag = 0
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--json":
            as_json = True
            i += 1
        elif a in ("--max-lag", "--lag"):
            if i + 1 >= len(argv):
                print(f"correlate: {a} 需要 0–3 的整数", file=sys.stderr)
                return 2
            try:
                max_lag = int(argv[i + 1])
            except ValueError:
                print(f"correlate: {a} 需要 0–3 的整数", file=sys.stderr)
                return 2
            if not (0 <= max_lag <= MAX_ALLOWED_LAG):
                print(f"correlate: {a} 必须在 0–{MAX_ALLOWED_LAG} 之间", file=sys.stderr)
                return 2
            i += 2
        elif a == "--min-samples":
            if i + 1 >= len(argv):
                print("correlate: --min-samples 需要整数", file=sys.stderr)
                return 2
            try:
                min_samples = int(argv[i + 1])
            except ValueError:
                print("correlate: --min-samples 需要整数", file=sys.stderr)
                return 2
            if min_samples < 2:
                print("correlate: --min-samples 至少为 2", file=sys.stderr)
                return 2
            i += 2
        elif a == "--month":
            if i + 1 >= len(argv):
                print("correlate: --month 需要 YYYYMM", file=sys.stderr)
                return 2
            try:
                month = int(argv[i + 1])
                y, m = divmod(month, 100)
                if not (2000 <= y <= 2100 and 1 <= m <= 12):
                    raise ValueError
            except ValueError:
                print("correlate: --month 格式应为 YYYYMM", file=sys.stderr)
                return 2
            i += 2
        else:
            print(f"correlate: 未知参数: {a}", file=sys.stderr)
            return 2

    conn = init_db()
    try:
        data = collect(conn, min_samples=min_samples, month=month, max_lag=max_lag)
    finally:
        conn.close()

    if as_json:
        sys.stdout.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    else:
        sys.stdout.write(render(data))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

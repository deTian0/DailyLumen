"""H1/H2：下周实验推荐与前后评估（纯函数，零 I/O）。

``recommend`` 最多给出 ``max_active`` 条提案；``evaluate`` 用前后窗口均值
对比，样本不足时只给「数据不足」。不写库、不自动生效。
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

# 与附录 A4 ``EXPERIMENT_MAX_ACTIVE`` 对齐；settings 可在上层覆盖传入。
EXPERIMENT_MAX_ACTIVE = 3
# 与 C3 correlate 样本门槛思想对齐
DEFAULT_MIN_DAYS = 21

_OUTCOME_EFFECTIVE = "有效"
_OUTCOME_NO_CHANGE = "无明显变化"
_OUTCOME_INSUFFICIENT = "数据不足"

# 指标 → 改善方向（anomaly low/high 时的默认实验方向）
_METRIC_DEFAULT_DIRECTION: dict[str, str] = {
    "sleep_h": "up",
    "phone_h": "down",
    "deepwork_h": "up",
    "learn_h": "up",
    "system_score": "up",
    "bedtime": "down",  # 更早入睡 = 分钟数更小（跨午夜另议，此处仅规则默认）
}

_METRIC_LABELS: dict[str, str] = {
    "sleep_h": "睡眠时长",
    "phone_h": "手机屏幕",
    "deepwork_h": "深度工作",
    "learn_h": "学习投入",
    "system_score": "系统分",
    "bedtime": "入睡时间",
}


def recommend(
    signals: Mapping[str, Any] | None,
    history: Sequence[Mapping[str, Any]] | None = None,
    *,
    max_active: int = EXPERIMENT_MAX_ACTIVE,
) -> list[dict[str, Any]]:
    """基于异常 / 承诺连败 / 相关性信号，推荐 ≤ ``max_active`` 个实验提案。

    ``signals`` 约定（均可选）::

        {
          "anomalies": [{"metric", "direction", "label", ...}, ...],  # 来自 anomaly
          "promise_miss_streaks": [{"bucket", "streak", ...}, ...],
          "correlate": [{"left", "right", "r", "sufficient"}, ...],
          "data_completeness": {"total_missing": int, ...},  # 过大则抑制
        }

    ``history``：已有实验（含 active/proposed），用于去重 metric。
    """
    if max_active <= 0:
        return []
    sig = dict(signals or {})
    completeness = sig.get("data_completeness") or {}
    # 近窗缺失过多时不荐，避免数据不足实验
    total_missing = int(completeness.get("total_missing") or 0)
    if total_missing >= 28:  # ~两指标×14 天量级
        return []

    taken_metrics = {
        str(h.get("metric"))
        for h in (history or [])
        if str(h.get("status") or "") in ("active", "proposed", "done")
        and h.get("metric")
    }

    proposals: list[dict[str, Any]] = []

    for a in sig.get("anomalies") or []:
        metric = str(a.get("metric") or "")
        if not metric or metric in taken_metrics:
            continue
        direction = _direction_from_anomaly(a)
        target = _target_from_anomaly(a, direction)
        label = str(a.get("label") or _METRIC_LABELS.get(metric, metric))
        proposals.append({
            "title": _title_for(metric, direction, target),
            "metric": metric,
            "target": target,
            "direction": direction,
            "rationale": (
                f"近窗 {label} 相对基线偏{('高' if a.get('direction') == 'high' else '低')}"
                f"（z={a.get('z')}）"
            ),
            "source": "anomaly",
        })
        taken_metrics.add(metric)

    for miss in sig.get("promise_miss_streaks") or []:
        if len(proposals) >= max_active:
            break
        bucket = str(miss.get("bucket") or "habit")
        metric = f"promise:{bucket}"
        if metric in taken_metrics:
            continue
        streak = int(miss.get("streak") or 0)
        if streak < 2:
            continue
        proposals.append({
            "title": f"降低「{bucket}」承诺难度并连续兑现",
            "metric": metric,
            "target": 1.0,
            "direction": "reach",
            "rationale": f"承诺桶 {bucket} 已连续未兑现 {streak} 天",
            "source": "promise_miss",
        })
        taken_metrics.add(metric)

    for pair in sig.get("correlate") or []:
        if len(proposals) >= max_active:
            break
        if not pair.get("sufficient"):
            continue
        left = str(pair.get("left") or "")
        right = str(pair.get("right") or "")
        # 常见可行动对：phone↔sleep
        if {left, right} >= {"phone_h", "sleep_h"} or (
            "app_usage" in left and right == "sleep_h"
        ):
            metric = "phone_h"
            if metric in taken_metrics:
                continue
            proposals.append({
                "title": "将手机屏幕压到基线以下以观察睡眠",
                "metric": metric,
                "target": None,
                "direction": "down",
                "rationale": (
                    f"相关 {left}↔{right} r={pair.get('r')}（相关≠因果，作实验假设）"
                ),
                "source": "correlate",
            })
            taken_metrics.add(metric)

    return proposals[:max_active]


def evaluate(
    before: Sequence[float] | None,
    after: Sequence[float] | None,
    *,
    direction: str = "up",
    target: float | None = None,
    min_days: int = DEFAULT_MIN_DAYS,
    epsilon_ratio: float = 0.02,
) -> dict[str, Any]:
    """对比实验前后序列，返回 ``有效`` / ``无明显变化`` / ``数据不足``。

    - 任一侧有效点数 < ``min_days`` → 数据不足
    - ``direction=up|down``：看均值是否朝改善方向变动超过 ``epsilon_ratio``
    - ``direction=reach``：看 after 均值是否达到 ``target``（缺 target 则退化为 up）
    """
    b = [float(x) for x in (before or []) if x is not None]
    a = [float(x) for x in (after or []) if x is not None]
    if len(b) < min_days or len(a) < min_days:
        return {
            "outcome": _OUTCOME_INSUFFICIENT,
            "before_n": len(b),
            "after_n": len(a),
            "before_mean": _mean(b),
            "after_mean": _mean(a),
            "min_days": min_days,
            "delta": None,
        }

    bm = _mean(b)
    am = _mean(a)
    assert bm is not None and am is not None
    delta = am - bm
    scale = max(abs(bm), 1e-6)
    eps = abs(scale * epsilon_ratio)

    dir_key = (direction or "up").lower()
    if dir_key == "reach":
        if target is None:
            dir_key = "up"
        else:
            ok = am >= float(target) - eps
            return {
                "outcome": _OUTCOME_EFFECTIVE if ok else _OUTCOME_NO_CHANGE,
                "before_n": len(b),
                "after_n": len(a),
                "before_mean": round(bm, 4),
                "after_mean": round(am, 4),
                "min_days": min_days,
                "delta": round(delta, 4),
                "target": float(target),
            }

    if dir_key == "down":
        improved = delta < -eps
        worsened = delta > eps
    else:  # up
        improved = delta > eps
        worsened = delta < -eps

    if improved:
        outcome = _OUTCOME_EFFECTIVE
    elif worsened or abs(delta) <= eps:
        # 变差或几乎不动 → 无明显变化（反向明显时仍归「无明显变化」，
        # 避免把「有害」误标为有效；上层可看 delta）
        outcome = _OUTCOME_NO_CHANGE
    else:
        outcome = _OUTCOME_NO_CHANGE

    return {
        "outcome": outcome,
        "before_n": len(b),
        "after_n": len(a),
        "before_mean": round(bm, 4),
        "after_mean": round(am, 4),
        "min_days": min_days,
        "delta": round(delta, 4),
    }


def _mean(xs: Sequence[float]) -> float | None:
    if not xs:
        return None
    return sum(xs) / len(xs)


def _direction_from_anomaly(a: Mapping[str, Any]) -> str:
    metric = str(a.get("metric") or "")
    default = _METRIC_DEFAULT_DIRECTION.get(metric, "up")
    # 偏高且默认要降（如 phone_h）→ down；偏低且默认要升 → up
    adir = str(a.get("direction") or "")
    if adir == "high" and default == "down":
        return "down"
    if adir == "low" and default == "up":
        return "up"
    if adir == "high" and default == "up":
        # 已经偏高却默认向上的指标（少见）→ 维持/观察，用 reach 当前值
        return "reach"
    if adir == "low" and default == "down":
        return "reach"
    return default


def _target_from_anomaly(a: Mapping[str, Any], direction: str) -> float | None:
    mean = a.get("mean")
    if mean is None:
        return None
    m = float(mean)
    if direction == "up":
        return round(m * 1.05, 3)  # 略高于基线
    if direction == "down":
        return round(m * 0.95, 3)
    return round(m, 3)


def _title_for(metric: str, direction: str, target: float | None) -> str:
    label = _METRIC_LABELS.get(metric, metric)
    if direction == "down":
        tip = f"压低{label}"
    elif direction == "reach":
        tip = f"稳住{label}"
    else:
        tip = f"提升{label}"
    if target is not None:
        return f"{tip}（目标 ≈ {target}）"
    return tip

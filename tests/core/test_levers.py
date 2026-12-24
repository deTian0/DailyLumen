"""A1 · 个人状态开关公式纯函数测试。"""
from __future__ import annotations

from review_tool.core.levers import compute_levers, fmt_bedtime_min, parse_bedtime_minutes


def test_parse_bedtime_minutes():
    assert parse_bedtime_minutes("23:30") == -30.0
    assert parse_bedtime_minutes("00:30") == 30.0
    assert parse_bedtime_minutes("01:00") == 60.0
    assert parse_bedtime_minutes(23 * 60 + 45) == -15.0
    assert parse_bedtime_minutes(None) is None
    assert fmt_bedtime_min(-30.0) == "23:30"
    assert fmt_bedtime_min(30.0) == "00:30"


def test_compute_levers_energy_sufficient():
    rows = []
    for i in range(10):
        rows.append({
            "date": f"2026-10-{i + 1:02d}",
            "energy": "高",
            "sleep_h": 8.0 + (i % 2) * 0.2,
            "bedtime_min": "22:30",
            "phone_h": 2.0,
            "exercise_min": 45,
        })
    for i in range(10):
        rows.append({
            "date": f"2026-10-{i + 11:02d}",
            "energy": "低",
            "sleep_h": 5.5 + (i % 2) * 0.2,
            "bedtime_min": "01:00",
            "phone_h": 6.0,
            "exercise_min": 0,
        })
    # 中精力应被忽略
    rows.append({"date": "2026-10-25", "energy": "中", "sleep_h": 7.0})

    res = compute_levers(rows, target="energy", top_n=3)
    assert res["sufficient"] is True
    assert res["sample_warning"] is None
    assert res["high_group_n"] == 10
    assert res["low_group_n"] == 10
    assert len(res["top_levers"]) == 3
    keys = {lv["key"] for lv in res["top_levers"]}
    assert "sleep_h" in keys or "phone_h" in keys or "exercise_min" in keys


def test_compute_levers_work_sample_warning():
    rows = [
        {"date": f"2026-11-{i + 1:02d}", "deepwork_h": float(i), "sleep_h": 6.0 + i * 0.2}
        for i in range(12)
    ]
    res = compute_levers(rows, target="work", top_n=3)
    assert res["sufficient"] is False
    assert res["sample_warning"] == "样本不足，仅供参考"
    assert res["high_group_n"] == 3
    assert res["low_group_n"] == 3

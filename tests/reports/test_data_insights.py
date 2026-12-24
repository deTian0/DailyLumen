"""个人数据资产洞察集成测试（F3/F4/F5, A2/A3/A4/A5）。"""
from __future__ import annotations

from pathlib import Path

from review_tool.pipeline.search_index import rebuild_search_index
from review_tool.pipeline.weread_notes import export_all_weread_notes
from review_tool.reports.period_review import collect_whitepaper, render_whitepaper_markdown
from review_tool.reports.persona import collect_persona
from review_tool.reports.search import run_search
from review_tool.reports.themes import collect_patterns
from review_tool.storage.db import init_db
from review_tool.storage.finance_repo import (
    compute_annual_summary,
    compute_diet_cost_health,
    compute_networth_series,
    upsert_balance_snapshot,
)


def _seed_sample_db(db_path: Path):
    conn = init_db(str(db_path))
    # daily_reviews
    for i in range(1, 13):
        d = f"2026-10-{i:02d}"
        is_low = i % 3 == 0
        conn.execute(
            "INSERT INTO daily_reviews("
            "date, weekday, iso_week, month, sleep_h, bedtime, phone_h, exercise_min, "
            "diet_kcal, protein_g, carbs_g, fat_g, energy, deepwork_h, "
            "health_score, work_score, learn_score, life_score, system_score, summary"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                d, "周五" if i == 3 else "周一", 40, 202610,
                5.5 if is_low else 8.0,
                "00:30" if is_low else "22:30",
                5.5 if is_low else 2.0,
                0 if is_low else 45,
                2100 if is_low else 1800,
                60 if is_low else 130,
                220, 60,
                "低" if is_low else "高",
                1.5 if is_low else 5.0,
                5 if is_low else 8,
                5 if is_low else 8,
                5 if is_low else 8,
                6 if is_low else 8,
                5.3 if is_low else 8.3,
                "熬夜状态差" if is_low else "精力充沛",
            ),
        )
    # fin_transactions
    txns = [
        ("h1", "suishouji", "income", "2026-10-01 09:00:00", "2026-10-01", "2026-10", 9, "职业收入", "工资", "招行", "", "CNY", 15000.0, "公司", "", "", "工资", 0, 1),
        ("h2", "suishouji", "expense", "2026-10-01 12:00:00", "2026-10-01", "2026-10", 12, "食品酒水", "早午晚餐", "招行", "", "CNY", 35.0, "餐厅", "", "", "午饭", 1, 0),
        ("h3", "suishouji", "expense", "2026-10-03 15:00:00", "2026-10-03", "2026-10", 15, "食品酒水", "咖啡饮品", "招行", "", "CNY", 18.0, "瑞幸", "", "", "咖啡", 1, 0),
        ("h4", "suishouji", "expense", "2026-10-05 10:00:00", "2026-10-05", "2026-10", 10, "学习进修", "AI订阅", "招行", "", "CNY", 140.0, "OpenAI ChatGPT Plus", "", "", "订阅", 1, 0),
        ("h5", "suishouji", "expense", "2026-10-06 10:00:00", "2026-10-06", "2026-10", 10, "休闲娱乐", "会员", "招行", "", "CNY", 15.0, "iCloud", "", "", "云空间订阅", 1, 0),
        ("h6", "suishouji", "expense", "2026-10-06 18:00:00", "2026-10-06", "2026-10", 18, "食品酒水", "早午晚餐", "招行", "", "CNY", 80.0, "牛排馆", "", "", "高蛋白晚餐", 1, 0),
    ]
    conn.executemany(
        "INSERT INTO fin_transactions("
        "txn_hash, source, txn_type, occurred_at, date, month, hour, "
        "cat1, cat2, account, account_to, currency, amount, merchant, project, recorder, note, "
        "counts_in_spend, counts_in_income"
        ") VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        txns,
    )
    upsert_balance_snapshot(conn, month="2026-09", account="活期", kind="asset", balance=20000.0)
    upsert_balance_snapshot(conn, month="2026-10", account="活期", kind="asset", balance=25000.0)
    upsert_balance_snapshot(conn, month="2026-10", account="信用卡", kind="debt", balance=2000.0)
    conn.commit()
    return conn


def test_finance_year_networth_diet(tmp_path: Path):
    conn = _seed_sample_db(tmp_path / "test.db")
    try:
        fy = compute_annual_summary(conn, 2026)
        assert fy["available"] is True
        assert fy["income_total"] == 15000.0
        assert fy["expense_total"] == 288.0
        assert fy["small_freq_count"] == 2
        assert len(fy["subscriptions"]) == 2
        assert fy["subscriptions"][0]["total"] == 140.0

        nw = compute_networth_series(conn, months=12, target_months=6)
        assert nw["available"] is True
        assert len(nw["items"]) == 2
        assert nw["items"][1]["net_worth"] == 23000.0
        assert nw["items"][1]["mom_delta"] == 3000.0

        diet = compute_diet_cost_health(conn, months=3, protein_target=120.0)
        assert diet["available"] is True
        assert diet["matched_days"] == 3
        assert diet["meal_total"] == 115.0
        assert diet["drink_snack_total"] == 18.0
        assert diet["cost_per_protein_g"] is not None
    finally:
        conn.close()


def test_patterns_persona_whitepaper(tmp_path: Path):
    conn = _seed_sample_db(tmp_path / "test.db")
    try:
        pat = collect_patterns(conn, days=90, end="2026-10-20")
        assert pat["low_state_days"] == 4
        assert pat["summary_line"]
        co_map = {c["key"]: c["rate_pct"] for c in pat["cooccurrence"]}
        assert co_map["bed_late"] == 100.0
        assert co_map["screen_high"] == 100.0

        p = collect_persona(conn, days=90)
        assert "个人使用说明书" in p["markdown"]
        assert len(p["sections"]) == 5

        wp = collect_whitepaper(conn, 2026)
        assert wp is not None
        md = render_whitepaper_markdown(wp)
        assert "2026 年度个人白皮书" in md
        assert "订阅" in md
    finally:
        conn.close()


class _FakeWeReadClient:
    def notebooks(self, count=100, last_sort=None):
        return {
            "books": [
                {"bookId": "b1", "book": {"title": "深度工作", "author": "卡尔·纽波特"}},
            ],
            "hasMore": 0,
        }

    def bookmarklist(self, book_id: str):
        return {
            "chapters": [{"chapterUid": 1, "title": "第一章"}],
            "updated": [
                {"bookmarkId": "bm-1", "chapterUid": 1, "markText": "专注力是稀缺资源。", "createTime": 1700000000},
            ],
        }


def test_weread_notes_export_and_search(tmp_path: Path):
    notes_dir = tmp_path / "微信读书笔记"
    res = export_all_weread_notes(
        out_dir=str(notes_dir),
        client=_FakeWeReadClient(),
        delay_s=0,
    )
    assert res["books_exported"] == 1
    assert res["notes_added"] == 1

    # 幂等重跑
    res2 = export_all_weread_notes(
        out_dir=str(notes_dir),
        client=_FakeWeReadClient(),
        delay_s=0,
    )
    assert res2["notes_added"] == 0

    search_db = tmp_path / "search.db"
    db_file = tmp_path / "empty.db"
    init_db(str(db_file)).close()
    info = rebuild_search_index(
        search_db_path=str(search_db),
        reviews_dir=str(tmp_path / "no_reviews"),
        notes_dir=str(notes_dir),
        db_path=str(db_file),
    )
    assert info["weread_notes"] == 1

    hit = run_search("专注力", source_type="weread_note", search_db_path=str(search_db))
    assert hit["count"] == 1
    assert hit["hits"][0]["source_type"] == "weread_note"
    assert "深度工作" in hit["hits"][0]["title"]

    from review_tool.reports.search import pick_daily_weread_highlight

    hl = pick_daily_weread_highlight(date_str="2026-12-24", seed=0, search_db_path=str(search_db))
    assert hl is not None
    assert hl["book"] == "深度工作"
    assert "专注力" in hl["text"]


def test_phase_a_b_c_dual_emergency_nudge_and_coach(tmp_path: Path):
    from review_tool.core.daily_nudge import select_daily_nudge
    from review_tool.reports.doctor import finance_health_status
    from review_tool.reports.finance import build_monthly_coach_context

    # 1. 双口径应急金
    conn = _seed_sample_db(tmp_path / "phase_abc.db")
    try:
        nw = compute_networth_series(conn, months=12, target_months=6)
        latest = nw["latest"]
        assert latest["emergency_months_total"] is not None
        assert latest["emergency_months_rigid"] is not None
        assert latest["emergency_months_rigid"] >= latest["emergency_months_total"]

        # 2. 财务健康守卫（2026-12-24 下，2026-11 缺快照）
        fh = finance_health_status(conn, today="2026-12-24")
        assert fh["available"] is True
        assert fh["snapshot_missing"] is True

        # 3. 月度 AI 教练包
        coach_md = build_monthly_coach_context(conn, "2026-10")
        assert "月度 AI 财务 × 成长教练包" in coach_md
        assert "个人使用说明书" in coach_md
        assert "最多 2 个消费/储蓄微实验" in coach_md
    finally:
        conn.close()

    # 4. daily_nudge 优先级队列
    n1 = select_daily_nudge(
        today_iso="2026-10-02",  # Friday (weekday=4)
        finance_summary={"budget_total_used_pct": 90.0, "drift_alerts": []},
        patterns={"weekday_dist": [{"weekday": 4, "label": "周五", "low_state_days": 3, "missed_promises": 1}]},
        levers={"top_levers": [{"label": "睡眠时长", "suggestion": "≥7.5h", "high_median_display": "8.0h"}]},
        yesterday_energy="低",
    )
    assert n1["kind"] == "finance_budget"

    n2 = select_daily_nudge(
        today_iso="2026-10-02",  # Friday
        finance_summary={"budget_total_used_pct": 50.0, "drift_alerts": []},
        patterns={"weekday_dist": [{"weekday": 4, "label": "周五", "low_state_days": 3, "missed_promises": 1}], "cooccurrence": []},
    )
    assert n2["kind"] == "weekday_risk"

    n3 = select_daily_nudge(
        today_iso="2026-10-05",  # Monday
        levers={"top_levers": [{"label": "睡眠时长", "suggestion": "≥7.5h", "high_median_display": "8.0h"}]},
        yesterday_energy="低",
    )
    assert n3["kind"] == "recovery_lever"

    assert select_daily_nudge(today_iso="2026-10-05") is None

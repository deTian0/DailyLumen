"""财务分析引擎与 CLI 单测（使用临时数据库与脱敏夹具）。"""
from __future__ import annotations

import json
from pathlib import Path

from review_tool.core.finance import (
    NATURE_FLEX,
    NATURE_INVEST,
    NATURE_RIGID,
    classify_expense_nature,
)
from review_tool.integrations.importers.suishouji_xlsx import compute_file_hash, parse_suishouji_xlsx
from review_tool.reports.finance import main as finance_cli
from review_tool.reports.finance import render_monthly_markdown
from review_tool.storage.db import open_db
from review_tool.storage.finance_repo import (
    apply_suishouji_rows,
    compute_cross_insights,
    compute_monthly_summary,
    upsert_balance_snapshot,
    upsert_budget,
)

from .test_finance_import import _BAL_HDR, _EXP_HDR, _INC_HDR, build_minimal_xlsx


def test_classify_expense_nature():
    assert classify_expense_nature("食品酒水", "早午晚餐") == NATURE_RIGID
    assert classify_expense_nature("食品酒水", "饮品咖啡") == NATURE_FLEX
    assert classify_expense_nature("学习进修", "软件订阅") == NATURE_INVEST
    assert classify_expense_nature("休闲娱乐", "运动健身") == NATURE_INVEST
    assert classify_expense_nature("休闲娱乐", "游戏娱乐") == NATURE_FLEX
    assert classify_expense_nature("医疗保健", "药品费") == NATURE_RIGID
    assert classify_expense_nature("金融保险", "商业保险") == NATURE_RIGID


def test_monthly_summary_and_cross_insights(tmp_path: Path):
    db_file = str(tmp_path / "analysis.db")
    sheets = {
        "支出": [
            _EXP_HDR,
            # 过去 2 个月基线（触发 2026-10 漂移预警）
            ["支出", "2026-08-10 12:00:00", "休闲娱乐", "休闲玩乐", "花呗", "CNY", 300.0, "", "", "", "", "me", "玩"],
            ["支出", "2026-09-10 12:00:00", "休闲娱乐", "休闲玩乐", "花呗", "CNY", 300.0, "", "", "", "", "me", "玩"],
            # 2026-10
            ["支出", "2026-10-01 12:00:00", "食品酒水", "早午晚餐", "招商银行", "CNY", 100.0, "", "", "", "", "me", "吃饭"],
            ["支出", "2026-10-02 23:30:00", "休闲娱乐", "休闲玩乐", "花呗", "CNY", 500.0, "", "", "", "", "me", "深夜娱乐"],
            ["支出", "2026-10-03 10:00:00", "学习进修", "软件订阅", "招商银行", "CNY", 120.0, "", "", "", "", "me", "订阅"],
            ["支出", "2026-10-03 19:00:00", "休闲娱乐", "运动健身", "招商银行", "CNY", 200.0, "", "", "", "", "me", "健身"],
            ["支出", "2026-10-04 08:00:00", "食品酒水", "饮品咖啡", "花呗", "CNY", 15.0, "", "", "", "", "me", "咖啡"],
        ],
        "收入": [
            _INC_HDR,
            ["收入", "2026-10-05 09:00:00", "职业收入", "工资收入", "招商银行", "CNY", 2000.0, "", "", "", "", "me", "工资"],
        ],
        "退款": [
            _BAL_HDR,
            ["退款", "2026-10-06 10:00:00", "休闲娱乐", "休闲玩乐", "花呗", "", "CNY", -50.0, "", "", "", "", "me", "退款"],
        ],
    }
    xlsx = build_minimal_xlsx(tmp_path / "m.xlsx", sheets)

    with open_db(db_file, init=True) as conn:
        apply_suishouji_rows(
            conn,
            file_hash=compute_file_hash(xlsx),
            file_name=xlsx.name,
            parsed=parse_suishouji_xlsx(xlsx),
        )
        upsert_budget(conn, month="default", cat1="_TOTAL_", amount=1000.0)
        upsert_budget(conn, month="default", cat1="学习进修", amount=150.0)
        upsert_balance_snapshot(conn, month="2026-10", account="招商银行", kind="asset", balance=3000.0)
        upsert_balance_snapshot(conn, month="2026-10", account="股票账户", kind="asset", balance=2000.0)
        upsert_balance_snapshot(conn, month="2026-10", account="花呗", kind="debt", balance=500.0)
        conn.commit()

        # 无复盘数据时优雅降级
        cross_empty = compute_cross_insights(conn, "2026-10")
        assert cross_empty["available"] is False
        assert cross_empty["late_night"]["count"] == 1

        # 注入复盘/学习/训练数据
        conn.execute(
            "INSERT INTO daily_reviews(date, month, system_score, sleep_h) VALUES (?, ?, ?, ?)",
            ("2026-10-02", "2026-10", 4.0, 5.5),
        )
        conn.execute(
            "INSERT INTO daily_reviews(date, month, system_score, sleep_h) VALUES (?, ?, ?, ?)",
            ("2026-10-03", "2026-10", 8.0, 8.0),
        )
        conn.execute(
            "INSERT INTO learning_logs(date, topic_key, topic, minutes) VALUES (?, ?, ?, ?)",
            ("2026-10-03", "python", "Python", 120.0),
        )
        conn.execute(
            "INSERT INTO training_sessions(date, session_key, total_min) VALUES (?, ?, ?)",
            ("2026-10-03", "s1", 45),
        )
        conn.commit()

        summary = compute_monthly_summary(conn, "2026-10")
        cross = compute_cross_insights(conn, "2026-10")

    # 100 + 500 + 120 + 200 + 15 - 50(refund) = 885
    assert summary["income_total"] == 2000.0
    assert summary["expense_total"] == 885.0
    assert summary["net_saving"] == 1115.0
    assert summary["saving_rate"] == 55.8
    assert summary["small_freq_count"] == 1
    assert summary["total_budget"] == 1000.0
    assert summary["by_nature"][NATURE_RIGID]["amount"] == 100.0
    assert summary["by_nature"][NATURE_INVEST]["amount"] == 320.0
    assert summary["by_nature"][NATURE_FLEX]["amount"] == 465.0
    assert summary["net_worth"] is not None
    assert summary["net_worth"]["net_worth"] == 4500.0
    assert summary["net_worth"]["liquid_asset"] == 3000.0
    assert summary["net_worth"]["emergency_months"] is not None
    assert any(a["cat1"] == "休闲娱乐" for a in summary["drift_alerts"])

    assert cross["available"] is True
    assert cross["mood_spend"]["low_day_flex_avg"] == 500.0
    assert cross["late_night"]["avg_sleep_h"] == 5.5
    assert cross["roi"]["learn_cost_per_hour"] == 60.0
    assert cross["roi"]["cost_per_session"] == 200.0

    md = render_monthly_markdown(summary, cross)
    assert "# 2026-10 月度财务复盘报告" in md
    assert "类别漂移预警" in md


def test_finance_cli_end_to_end(tmp_path: Path, capsys):
    db_file = str(tmp_path / "cli.db")
    xlsx = build_minimal_xlsx(
        tmp_path / "cli.xlsx",
        {
            "支出": [
                _EXP_HDR,
                ["支出", "2026-11-01 12:00:00", "食品酒水", "早午晚餐", "招商银行", "CNY", 30.0, "", "", "", "", "me", "午饭"],
            ],
            "收入": [
                _INC_HDR,
                ["收入", "2026-11-05 09:00:00", "职业收入", "工资收入", "招商银行", "CNY", 1000.0, "", "", "", "", "me", "工资"],
            ],
        },
    )

    assert finance_cli(["import", str(xlsx), "--db", db_file]) == 0
    assert "预览" in capsys.readouterr().out

    assert finance_cli(["import", str(xlsx), "--yes", "--db", db_file]) == 0
    assert "完成" in capsys.readouterr().out

    assert finance_cli(["snapshot", "--month", "2026-11", "--account", "招商银行", "--kind", "asset", "--balance", "5000", "--db", db_file]) == 0
    assert finance_cli(["snapshot", "--list", "--month", "2026-11", "--db", db_file]) == 0
    assert "5,000.00" in capsys.readouterr().out

    assert finance_cli(["budget", "--cat", "_TOTAL_", "--amount", "3000", "--db", db_file]) == 0
    assert finance_cli(["budget", "--list", "--month", "2026-11", "--db", db_file]) == 0
    assert "3,000.00" in capsys.readouterr().out

    assert finance_cli(["monthly", "2026-11", "--json", "--db", db_file]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["summary"]["net_saving"] == 970.0

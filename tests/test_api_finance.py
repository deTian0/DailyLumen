"""财务 Web API 单测（FastAPI TestClient + 临时 DB + 合成 .xlsx）。"""
from __future__ import annotations

import base64
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from review_tool.api.queries import QueryError
from review_tool.api.routes_finance import build_router
from review_tool.reports.finance import render_monthly_markdown
from review_tool.storage.db import open_db
from review_tool.storage.finance_repo import compute_cross_insights, compute_monthly_summary

from .test_finance_import import _BAL_HDR, _EXP_HDR, _INC_HDR, build_minimal_xlsx


def _make_client(db_path: str, *, write_enabled: bool = False) -> TestClient:
    app = FastAPI()

    @app.exception_handler(QueryError)
    async def _on_query_error(_req, exc: QueryError) -> JSONResponse:
        return JSONResponse(status_code=exc.status, content={"error": {"code": exc.code, "message": exc.message}})

    app.include_router(build_router(db_path=db_path, write_enabled=write_enabled))
    return TestClient(app)


def _sample_xlsx_b64(tmp_path: Path, name: str = "sample.xlsx", extra: bool = False) -> str:
    sheets: dict[str, list[list[object]]] = {
        "支出": [
            _EXP_HDR,
            ["支出", "2026-09-10 12:00:00", "休闲娱乐", "休闲玩乐", "花呗", "CNY", 300.0, "", "", "", "", "me", "玩"],
            ["支出", "2026-10-01 12:00:00", "食品酒水", "早午晚餐", "招商银行", "CNY", 100.0, "", "", "", "", "me", "吃饭"],
            ["支出", "2026-10-02 23:30:00", "休闲娱乐", "休闲玩乐", "花呗", "CNY", 500.0, "", "", "", "", "me", "深夜娱乐"],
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
    if extra:
        sheets["支出"].append(
            ["支出", "2026-10-07 18:00:00", "学习进修", "软件订阅", "招商银行", "CNY", 68.0, "", "", "", "", "me", "订阅"]
        )
    xlsx_path = build_minimal_xlsx(tmp_path / name, sheets)
    return base64.b64encode(xlsx_path.read_bytes()).decode("ascii")


def test_readonly_mode_blocks_write_routes(tmp_path: Path):
    db_file = str(tmp_path / "ro.db")
    with open_db(db_file, init=True) as conn:
        conn.commit()
    client = _make_client(db_file, write_enabled=False)

    assert client.get("/api/finance/months").status_code == 200
    assert client.get("/api/finance/monthly").status_code == 200
    assert client.get("/api/finance/trend").status_code == 200
    assert client.get("/api/finance/transactions?month=2026-10").status_code == 200
    assert client.get("/api/finance/snapshots").status_code == 200
    assert client.get("/api/finance/budgets").status_code == 200

    b64 = _sample_xlsx_b64(tmp_path)
    pv = client.post("/api/finance/import/preview", json={"file_name": "a.xlsx", "data_base64": b64})
    assert pv.status_code == 200
    assert pv.json()["total_rows"] == 5

    # 写路由未挂载 → 404/405
    for path, body in (
        ("/api/finance/import/confirm", {"preview_token": "x"}),
        ("/api/finance/snapshots", {"month": "2026-10", "items": [{"account": "a", "kind": "asset", "balance": 10}]}),
        ("/api/finance/budgets", {"month": "default", "items": [{"cat1": "_TOTAL_", "amount": 100}]}),
        ("/api/finance/overrides", {"txn_hash": "12345678", "cat1": "学习进修"}),
    ):
        r = client.post(path, json=body)
        assert r.status_code in (404, 405), f"Expected 404/405 for {path}, got {r.status_code}"


def test_import_preview_confirm_and_duplicate(tmp_path: Path):
    db_file = str(tmp_path / "rw.db")
    with open_db(db_file, init=True) as conn:
        conn.commit()
    client = _make_client(db_file, write_enabled=True)
    b64 = _sample_xlsx_b64(tmp_path)

    pv = client.post("/api/finance/import/preview", json={"file_name": "ledger.xlsx", "data_base64": b64})
    assert pv.status_code == 200
    token = pv.json()["preview_token"]
    assert pv.json()["to_insert"] == 5

    cf = client.post("/api/finance/import/confirm", json={"preview_token": token})
    assert cf.status_code == 200
    assert cf.json()["status"] == "ok"
    assert cf.json()["record_count"] == 5

    # 重复使用同一 token -> 400
    cf_again = client.post("/api/finance/import/confirm", json={"preview_token": token})
    assert cf_again.status_code == 400

    # 重复导入同文件 -> skipped_duplicate
    pv2 = client.post("/api/finance/import/preview", json={"file_name": "ledger.xlsx", "data_base64": b64})
    assert pv2.json()["already_imported"] is True
    cf2 = client.post("/api/finance/import/confirm", json={"preview_token": pv2.json()["preview_token"]})
    assert cf2.json()["status"] == "skipped_duplicate"

    # force=True 可覆盖
    pv3 = client.post("/api/finance/import/preview", json={"file_name": "ledger.xlsx", "data_base64": b64})
    cf3 = client.post("/api/finance/import/confirm", json={"preview_token": pv3.json()["preview_token"], "force": True})
    assert cf3.json()["status"] == "ok"


def test_snapshots_budgets_overrides_and_cli_parity(tmp_path: Path):
    db_file = str(tmp_path / "parity.db")
    with open_db(db_file, init=True) as conn:
        conn.commit()
    client = _make_client(db_file, write_enabled=True)
    b64 = _sample_xlsx_b64(tmp_path)
    pv = client.post("/api/finance/import/preview", json={"file_name": "p.xlsx", "data_base64": b64}).json()
    client.post("/api/finance/import/confirm", json={"preview_token": pv["preview_token"]})

    # 快照（负债正数自动转负）
    snap_res = client.post(
        "/api/finance/snapshots",
        json={
            "month": "2026-10",
            "items": [
                {"account": "招商银行", "kind": "asset", "balance": 10000},
                {"account": "花呗", "kind": "debt", "balance": 500},
            ],
        },
    )
    assert snap_res.status_code == 200
    assert snap_res.json()["net_worth"]["net_worth"] == 9500.0

    # 预算
    b_res = client.post(
        "/api/finance/budgets",
        json={"month": "default", "items": [{"cat1": "_TOTAL_", "amount": 1500}]},
    )
    assert b_res.status_code == 200
    assert b_res.json()["effective"]["_TOTAL_"] == 1500.0

    # 流水查询与人工覆盖
    txns = client.get("/api/finance/transactions?month=2026-10&txn_type=expense").json()
    assert txns["total"] == 2
    target_hash = txns["items"][0]["txn_hash"]
    ov_res = client.post(
        "/api/finance/overrides",
        json={"txn_hash": target_hash, "cat1": "学习进修", "cat2": "培训进修", "tag": "自我投资"},
    )
    assert ov_res.status_code == 200

    txns_after = client.get("/api/finance/transactions?month=2026-10&cat1=学习进修").json()
    assert txns_after["total"] == 1
    assert txns_after["items"][0]["has_override"] is True
    assert txns_after["items"][0]["tag"] == "自我投资"

    # 与直接调用 CLI 共享函数结果完全一致
    monthly_api = client.get("/api/finance/monthly?month=2026-10").json()
    with open_db(db_file, init=True) as conn:
        expected_summary = compute_monthly_summary(conn, "2026-10")
        expected_cross = compute_cross_insights(conn, "2026-10")
        expected_md = render_monthly_markdown(expected_summary, expected_cross)
    assert monthly_api["summary"] == expected_summary
    assert monthly_api["markdown"] == expected_md

    # 趋势按月升序
    trend = client.get("/api/finance/trend?months=12").json()["items"]
    assert [t["month"] for t in trend] == ["2026-09", "2026-10"]
    assert trend[1]["net_worth"] == 9500.0

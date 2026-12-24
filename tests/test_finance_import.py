"""财务导入与迁移单测（使用临时构造的脱敏 .xlsx 夹具，不引用 local/）。"""
from __future__ import annotations

import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

from review_tool.integrations.importers.suishouji_xlsx import compute_file_hash, parse_suishouji_xlsx
from review_tool.storage.db import open_db
from review_tool.storage.finance_repo import (
    apply_suishouji_rows,
    preview_suishouji_rows,
    upsert_override,
)
from review_tool.storage.migrations.registry import run_migrations
from review_tool.storage.schema_defs import SCHEMA_VERSION


def _col_letter(idx: int) -> str:
    s = ""
    n = idx + 1
    while n > 0:
        n, rem = divmod(n - 1, 26)
        s = chr(ord("A") + rem) + s
    return s


def build_minimal_xlsx(path: Path, sheets: dict[str, list[list[object]]]) -> Path:
    """用纯标准库构造最小合法 `.xlsx`（inlineStr + 数值单元格）。"""
    sheet_names = list(sheets.keys())
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        ct_overrides = "".join(
            f'<Override PartName="/xl/worksheets/sheet{i}.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            for i in range(1, len(sheet_names) + 1)
        )
        zf.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            f"{ct_overrides}</Types>",
        )
        zf.writestr(
            "_rels/.rels",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
            'Target="xl/workbook.xml"/></Relationships>',
        )
        wb_sheets = "".join(
            f'<sheet name="{escape(name)}" sheetId="{i}" r:id="rId{i}"/>'
            for i, name in enumerate(sheet_names, start=1)
        )
        zf.writestr(
            "xl/workbook.xml",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            f"<sheets>{wb_sheets}</sheets></workbook>",
        )
        wb_rels = "".join(
            f'<Relationship Id="rId{i}" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
            f'Target="worksheets/sheet{i}.xml"/>'
            for i in range(1, len(sheet_names) + 1)
        )
        zf.writestr(
            "xl/_rels/workbook.xml.rels",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            f"{wb_rels}</Relationships>",
        )
        for i, name in enumerate(sheet_names, start=1):
            row_xmls: list[str] = []
            for r_idx, row in enumerate(sheets[name], start=1):
                cell_xmls: list[str] = []
                for c_idx, val in enumerate(row):
                    if val is None or val == "":
                        continue
                    ref = f"{_col_letter(c_idx)}{r_idx}"
                    if isinstance(val, (int, float)):
                        cell_xmls.append(f'<c r="{ref}"><v>{val}</v></c>')
                    else:
                        txt = escape(str(val))
                        cell_xmls.append(f'<c r="{ref}" t="inlineStr"><is><t>{txt}</t></is></c>')
                row_xmls.append(f'<row r="{r_idx}">{"".join(cell_xmls)}</row>')
            zf.writestr(
                f"xl/worksheets/sheet{i}.xml",
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                f'<sheetData>{"".join(row_xmls)}</sheetData></worksheet>',
            )
    return path


_EXP_HDR = ["交易类型", "日期", "一级分类", "二级分类", "支出账户", "账户币种", "金额", "成员", "商家", "项目分类", "项目", "记账人", "备注"]
_INC_HDR = ["交易类型", "日期", "一级分类", "二级分类", "收入账户", "账户币种", "金额", "成员", "商家", "项目分类", "项目", "记账人", "备注"]
_BAL_HDR = ["交易类型", "日期", "一级分类", "二级分类", "账户1", "账户2", "账户币种", "金额", "成员", "商家", "项目分类", "项目", "记账人", "备注"]
_TRN_HDR = ["交易类型", "日期", "一级分类", "二级分类", "转出账户", "转入账户", "账户币种", "金额", "成员", "商家", "项目分类", "项目", "记账人", "备注"]


def _sample_sheets() -> dict[str, list[list[object]]]:
    return {
        "支出": [
            _EXP_HDR,
            # 同秒同金额两笔，验证 seq 去重序号
            ["支出", "2026-10-01 12:00:00", "食品酒水", "早午晚餐  ", "招商银行", "CNY", 25.5, "", "食堂", "", "", "me", "午饭"],
            ["支出", "2026-10-01 12:00:00", "食品酒水", "早午晚餐  ", "招商银行", "CNY", 25.5, "", "食堂", "", "", "me", "午饭"],
        ],
        "收入": [
            _INC_HDR,
            ["收入", "2026-10-05 09:00:00", "职业收入", "工资收入  ", "招商银行", "CNY", 10000.0, "", "", "", "", "me", "月薪"],
        ],
        "退款": [
            _BAL_HDR,
            ["退款", "2026-10-06 10:00:00", "食品酒水", "早午晚餐  ", "招商银行", "", "CNY", -10.0, "", "", "", "", "me", "退款"],
        ],
        "转账": [
            _TRN_HDR,
            ["转账", "2026-10-07 11:00:00", "", "", "招商银行", "余额宝", "CNY", 500.0, "", "", "", "", "me", "转入"],
        ],
        "余额变更": [
            _BAL_HDR,
            ["余额变更", "2026-10-08 00:00:00", "", "", "招商银行", "", "CNY", -100.0, "", "", "", "", "me", "调账"],
        ],
        "负债变更": [
            _BAL_HDR,
            ["负债变更", "2026-10-08 00:00:00", "", "", "信用卡", "", "CNY", 50.0, "", "", "", "", "me", "调账"],
        ],
    }


def test_migration_v20_idempotent(tmp_path: Path):
    db_file = str(tmp_path / "test.db")
    res1 = run_migrations(db_file)
    assert res1["version_after"] == SCHEMA_VERSION == 20
    assert res1["integrity_check"] == "ok"
    assert res1["foreign_key_issues"] == []

    # 幂等重跑
    res2 = run_migrations(db_file)
    assert res2["version_before"] == 20
    assert res2["version_after"] == 20
    assert res2["applied"] == []


def test_parse_6_sheets_and_hash_uniqueness(tmp_path: Path):
    xlsx = build_minimal_xlsx(tmp_path / "sample.xlsx", _sample_sheets())
    rows = parse_suishouji_xlsx(xlsx)
    assert len(rows) == 7
    hashes = {r["txn_hash"] for r in rows}
    assert len(hashes) == 7  # 同秒同金额两笔 hash 必须不同

    expenses = [r for r in rows if r["txn_type"] == "expense"]
    assert all(r["cat2"] == "早午晚餐" for r in expenses)  # 尾随空格已 strip
    refunds = [r for r in rows if r["txn_type"] == "refund"]
    assert len(refunds) == 1
    assert refunds[0]["amount"] == -10.0
    assert refunds[0]["counts_in_spend"] == 1


def test_preview_apply_dedup_and_preserve_overrides(tmp_path: Path):
    db_file = str(tmp_path / "fin.db")
    xlsx1 = build_minimal_xlsx(tmp_path / "v1.xlsx", _sample_sheets())

    with open_db(db_file, init=True) as conn:
        h1 = compute_file_hash(xlsx1)
        p1 = parse_suishouji_xlsx(xlsx1)
        pv = preview_suishouji_rows(conn, file_hash=h1, file_name=xlsx1.name, parsed=p1)
        assert pv["total_rows"] == 7
        assert pv["to_insert"] == 7
        assert pv["already_imported"] is False
        # 预览不写库
        cnt = conn.execute("SELECT COUNT(*) FROM fin_transactions").fetchone()[0]
        assert cnt == 0

        res1 = apply_suishouji_rows(conn, file_hash=h1, file_name=xlsx1.name, parsed=p1)
        conn.commit()
        assert res1["status"] == "ok"
        assert res1["record_count"] == 7

        # 重复导入同文件 -> skipped_duplicate
        res_dup = apply_suishouji_rows(conn, file_hash=h1, file_name=xlsx1.name, parsed=p1)
        assert res_dup["status"] == "skipped_duplicate"

        # 添加一条人工覆盖标注
        first_hash = conn.execute(
            "SELECT txn_hash FROM fin_transactions WHERE txn_type='expense' LIMIT 1"
        ).fetchone()[0]
        upsert_override(conn, txn_hash=first_hash, cat1="人情往来", cat2="送礼请客", tag="请客")
        conn.commit()

        # 修改文件（新增 1 行）后按窗口替换重导
        sheets2 = _sample_sheets()
        sheets2["支出"].append(
            ["支出", "2026-10-09 18:00:00", "休闲娱乐", "运动健身", "微信钱包", "CNY", 88.0, "", "", "", "", "me", "羽毛球"]
        )
        xlsx2 = build_minimal_xlsx(tmp_path / "v2.xlsx", sheets2)
        h2 = compute_file_hash(xlsx2)
        p2 = parse_suishouji_xlsx(xlsx2)
        pv2 = preview_suishouji_rows(conn, file_hash=h2, file_name=xlsx2.name, parsed=p2)
        assert pv2["to_insert"] == 1
        assert pv2["unchanged"] == 7
        assert pv2["overrides_preserved"] == 1

        res2 = apply_suishouji_rows(conn, file_hash=h2, file_name=xlsx2.name, parsed=p2)
        conn.commit()
        assert res2["status"] == "ok"
        assert res2["record_count"] == 8
        assert res2["deleted"] == 7

        # 人工标注仍然完好无损
        ov = conn.execute(
            "SELECT cat1, cat2, tag FROM fin_txn_overrides WHERE txn_hash=?",
            (first_hash,),
        ).fetchone()
        assert tuple(ov) == ("人情往来", "送礼请客", "请客")

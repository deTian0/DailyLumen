"""随手记 6-Sheet 导出 `.xlsx` 零依赖解析器（仅使用 Python 标准库）。

支持 Sheet：`支出`、`收入`、`退款`、`转账`、`余额变更`、`负债变更`
（也兼容只含部分 Sheet 的导出）。按表头列名定位字段，不硬编码列下标。
"""
from __future__ import annotations

import hashlib
import re
import xml.etree.ElementTree as ET
import zipfile
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

_NS_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_NS_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_NS_PKG_REL = "http://schemas.openxmlformats.org/package/2006/relationships"

_SHEET_MAP: dict[str, tuple[str, int, int, str]] = {
    # sheet_name -> (txn_type, counts_in_spend, counts_in_income, amount_mode)
    "支出": ("expense", 1, 0, "abs"),
    "收入": ("income", 0, 1, "abs"),
    "退款": ("refund", 1, 0, "neg_abs"),
    "转账": ("transfer", 0, 0, "abs"),
    "余额变更": ("balance_adj", 0, 0, "raw"),
    "负债变更": ("debt_adj", 0, 0, "raw"),
}

_EXCEL_EPOCH = datetime(1899, 12, 30)
_CELL_REF_RE = re.compile(r"^([A-Za-z]+)(\d+)$")


def compute_file_hash(xlsx_path: str | Path) -> str:
    """计算文件的 SHA-256 hex 摘要（用于 ``import_log`` 去重）。"""
    h = hashlib.sha256()
    with open(xlsx_path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _col_index(cell_ref: str) -> int:
    m = _CELL_REF_RE.match(cell_ref)
    if not m:
        return 0
    col_str = m.group(1).upper()
    idx = 0
    for ch in col_str:
        idx = idx * 26 + (ord(ch) - ord("A") + 1)
    return idx - 1


def _strip_ns(tag: str) -> str:
    return tag.split("}", 1)[-1] if "}" in tag else tag


def _load_shared_strings(zf: zipfile.ZipFile) -> list[str]:
    if "xl/sharedStrings.xml" not in zf.namelist():
        return []
    root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
    out: list[str] = []
    for si in root:
        if _strip_ns(si.tag) != "si":
            continue
        parts: list[str] = []
        for elem in si.iter():
            if _strip_ns(elem.tag) == "t" and elem.text is not None:
                parts.append(elem.text)
        out.append("".join(parts))
    return out


def _workbook_sheets(zf: zipfile.ZipFile) -> list[tuple[str, str]]:
    """返回 ``[(sheet_name, zip_entry_path), ...]``。"""
    wb_root = ET.fromstring(zf.read("xl/workbook.xml"))
    rels_root = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))

    rid_to_target: dict[str, str] = {}
    for rel in rels_root:
        if _strip_ns(rel.tag) != "Relationship":
            continue
        rid = rel.attrib.get("Id", "")
        target = rel.attrib.get("Target", "").lstrip("/")
        if target and not target.startswith("xl/"):
            target = f"xl/{target}"
        rid_to_target[rid] = target

    sheets: list[tuple[str, str]] = []
    for elem in wb_root.iter():
        if _strip_ns(elem.tag) != "sheet":
            continue
        name = elem.attrib.get("name", "").strip()
        rid = elem.attrib.get(f"{{{_NS_REL}}}id", "") or elem.attrib.get("r:id", "")
        target = rid_to_target.get(rid, "")
        if name and target and target in zf.namelist():
            sheets.append((name, target))
    return sheets


def _cell_value(cell: ET.Element, shared_strings: list[str]) -> str:
    ctype = cell.attrib.get("t", "")
    if ctype == "inlineStr":
        parts: list[str] = []
        for elem in cell.iter():
            if _strip_ns(elem.tag) == "t" and elem.text is not None:
                parts.append(elem.text)
        return "".join(parts)

    v_elem = None
    for child in cell:
        if _strip_ns(child.tag) == "v":
            v_elem = child
            break
    if v_elem is None or v_elem.text is None:
        return ""
    raw = v_elem.text
    if ctype == "s":
        idx = int(raw)
        return shared_strings[idx] if 0 <= idx < len(shared_strings) else ""
    if ctype == "b":
        return "1" if raw == "1" else "0"
    return raw


def _read_sheet_rows(
    zf: zipfile.ZipFile,
    entry_path: str,
    shared_strings: list[str],
) -> list[list[str]]:
    root = ET.fromstring(zf.read(entry_path))
    rows: list[list[str]] = []
    for row_elem in root.iter():
        if _strip_ns(row_elem.tag) != "row":
            continue
        cells: dict[int, str] = {}
        max_col = -1
        for cell in row_elem:
            if _strip_ns(cell.tag) != "c":
                continue
            ref = cell.attrib.get("r", "")
            cidx = _col_index(ref) if ref else (max_col + 1)
            val = _cell_value(cell, shared_strings)
            cells[cidx] = val
            if cidx > max_col:
                max_col = cidx
        if max_col < 0:
            continue
        row = [cells.get(i, "") for i in range(max_col + 1)]
        if any(v.strip() for v in row):
            rows.append(row)
    return rows


def _norm_datetime(raw: str) -> str:
    txt = raw.strip()
    if not txt:
        return ""
    if re.match(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$", txt):
        return txt
    if re.match(r"^\d{4}-\d{2}-\d{2}$", txt):
        return f"{txt} 00:00:00"
    # Excel 序列日期（整数或浮点天数）
    try:
        serial = float(txt)
        if 20000 <= serial <= 80000:
            dt = _EXCEL_EPOCH + timedelta(days=serial)
            # 四舍五入到秒，避免浮点误差导致 23:59:59
            dt = dt + timedelta(milliseconds=500)
            return dt.strftime("%Y-%m-%d %H:%M:%S")
    except ValueError:
        pass
    try:
        dt = datetime.fromisoformat(txt.replace("/", "-"))
        return dt.strftime("%Y-%m-%d %H:%M:%S")
    except ValueError:
        return txt


def _parse_amount(raw: str, mode: str) -> float:
    cleaned = raw.strip().replace(",", "").replace("¥", "").replace("￥", "")
    if not cleaned:
        return 0.0
    val = float(cleaned)
    if mode == "abs":
        return round(abs(val), 2)
    if mode == "neg_abs":
        return round(-abs(val), 2)
    return round(val, 2)


def _txn_hash(
    source: str,
    txn_type: str,
    occurred_at: str,
    account: str,
    account_to: str,
    amount: float,
    note: str,
    seq: int,
) -> str:
    payload = f"{source}|{txn_type}|{occurred_at}|{account}|{account_to}|{amount:.2f}|{note}|{seq}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]


def parse_suishouji_xlsx(
    xlsx_path: str | Path,
    *,
    source: str = "suishouji",
) -> list[dict[str, Any]]:
    """解析随手记导出的 `.xlsx`，返回归一化的交易字典列表（带 ``txn_hash``）。"""
    path = Path(xlsx_path)
    if not path.is_file():
        raise FileNotFoundError(f"找不到文件: {path}")

    out: list[dict[str, Any]] = []
    seq_counter: dict[tuple[str, str, str, str, str, str, str], int] = defaultdict(int)

    with zipfile.ZipFile(path, "r") as zf:
        shared_strings = _load_shared_strings(zf)
        for sheet_name, entry_path in _workbook_sheets(zf):
            if sheet_name not in _SHEET_MAP:
                continue
            txn_type, counts_spend, counts_income, amount_mode = _SHEET_MAP[sheet_name]
            rows = _read_sheet_rows(zf, entry_path, shared_strings)
            if not rows:
                continue
            headers = [h.strip() for h in rows[0]]
            col_map = {h: i for i, h in enumerate(headers) if h}

            def _get(row: list[str], *names: str, _col_map: dict[str, int] = col_map) -> str:
                for n in names:
                    idx = _col_map.get(n)
                    if idx is not None and idx < len(row):
                        return row[idx].strip()
                return ""

            for row in rows[1:]:
                occurred_at = _norm_datetime(_get(row, "日期"))
                if not occurred_at:
                    continue
                date_str = occurred_at[:10]
                month_str = occurred_at[:7]
                hour: int | None = None
                if len(occurred_at) >= 13:
                    try:
                        hour = int(occurred_at[11:13])
                    except ValueError:
                        hour = None

                cat1 = _get(row, "一级分类")
                cat2 = _get(row, "二级分类")
                account = _get(row, "支出账户", "收入账户", "转出账户", "账户1")
                account_to = _get(row, "转入账户", "账户2")
                currency = _get(row, "账户币种") or "CNY"
                amount = _parse_amount(_get(row, "金额"), amount_mode)
                merchant = _get(row, "商家")
                project = _get(row, "项目")
                recorder = _get(row, "记账人")
                note = _get(row, "备注")

                key = (source, txn_type, occurred_at, account, account_to, f"{amount:.2f}", note)
                seq = seq_counter[key]
                seq_counter[key] += 1
                h = _txn_hash(source, txn_type, occurred_at, account, account_to, amount, note, seq)

                out.append({
                    "txn_hash": h,
                    "source": source,
                    "txn_type": txn_type,
                    "occurred_at": occurred_at,
                    "date": date_str,
                    "month": month_str,
                    "hour": hour,
                    "cat1": cat1,
                    "cat2": cat2,
                    "account": account,
                    "account_to": account_to,
                    "currency": currency,
                    "amount": amount,
                    "merchant": merchant,
                    "project": project,
                    "recorder": recorder,
                    "note": note,
                    "counts_in_spend": counts_spend,
                    "counts_in_income": counts_income,
                })

    return out

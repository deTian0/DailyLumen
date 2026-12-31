"""照片信息资产台账与结构化明细入库管道（v21）。

用法：
    python -m review_tool media sync-index   [--csv PATH] [--db PATH] [--json]
    python -m review_tool media sync-inbody  [--file PATH] [--db PATH] [--json]
    python -m review_tool media pending      [--ver N] [--since YYYY-MM-DD] [--category CAT] [--limit N] [--json] [--db PATH]
    python -m review_tool media ingest-json  <PATH|-> [--apply] [--overwrite] [--db PATH] [--json]
    python -m review_tool media status       [--ver N] [--json] [--db PATH]

设计目标：
- 把历史归档照片（索引.csv）沉淀进 ``media_assets`` 台账，按 ``extracted_ver`` 跟踪提取版本；
- 提供面向宿主 Agent（WorkBuddy 等）的幂等 JSON 落库协议 ``ingest-json``：默认 dry-run 校验，
  加 ``--apply`` 原子写入 ``daily_reviews`` / ``body_metrics`` / ``nutrition_items`` /
  ``app_usage`` / ``screen_hourly`` / ``cardio_rides`` / ``inbody_reports`` / ``media_assets``。
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from typing import Any

from ..config import BASE_DIR, DB_PATH, LOCAL_DIR
from ..core.util import clock_to_minutes
from ..storage.app_usage_repo import replace_app_usage
from ..storage.db import (
    COLUMNS,
    SCHEMA_VERSION,
    open_db,
    replace_nutrition_items,
    upsert,
    upsert_body_metrics,
    write_transaction,
)
from ..storage.media_store import (
    load_media_assets,
    mark_media_extracted,
    media_status_summary,
    upsert_cardio_ride,
    upsert_inbody_report,
    upsert_media_asset,
    upsert_screen_hourly,
)

DEFAULT_INDEX_CSV = os.path.join(LOCAL_DIR, "每日复盘", "影像", "历史归档", "索引.csv")
DEFAULT_INBODY_JSON = os.path.join(LOCAL_DIR, "身体档案", "身体成分记录.json")

# ingest-json 允许写入 daily_reviews 的客观字段白名单（绝不触碰四维分与系统分）
_ALLOWED_DAILY_FIELDS = frozenset(COLUMNS) - {
    "health_score", "work_score", "learn_score", "life_score",
    "system_score", "raw_path", "ingested_at",
}


def _to_float(val: Any) -> float | None:
    if val is None or val == "":
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def _extract_val(node: Any) -> Any:
    """兼容 ``{"value": 43.0, "ref": "..."}`` 与裸数值。"""
    if isinstance(node, dict) and "value" in node:
        return node["value"]
    return node


def _normalize_inbody_measurement(
    meas: dict[str, Any],
    *,
    subject: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """把 ``身体成分记录.json`` 的单条 measurement 展开为 ``inbody_reports`` 行字典。"""
    comp = meas.get("composition") or {}
    ctrl = meas.get("weight_control") or {}
    res = meas.get("research") or {}
    subject = subject or {}

    measured_at = str(meas.get("measured_at") or "").strip()
    date_str = str(meas.get("date") or (measured_at[:10] if measured_at else "")).strip()
    if not measured_at and date_str:
        measured_at = date_str

    segments = None
    if meas.get("muscle_balance") or meas.get("segmental_fat"):
        segments = {
            "muscle_balance": meas.get("muscle_balance"),
            "segmental_fat": meas.get("segmental_fat"),
        }

    return {
        "measured_at": measured_at,
        "date": date_str,
        "device": meas.get("device") or subject.get("device"),
        "inbody_score": meas.get("inbody_score"),
        "weight_kg": _extract_val(comp.get("weight_kg", meas.get("weight_kg"))),
        "skeletal_muscle_kg": _extract_val(
            comp.get("skeletal_muscle_mass_kg", meas.get("skeletal_muscle_kg"))
        ),
        "body_fat_mass_kg": _extract_val(
            comp.get("body_fat_mass_kg", meas.get("body_fat_mass_kg"))
        ),
        "muscle_mass_kg": _extract_val(comp.get("muscle_mass_kg", meas.get("muscle_mass_kg"))),
        "lean_body_mass_kg": _extract_val(
            comp.get("lean_body_mass_kg", meas.get("lean_body_mass_kg"))
        ),
        "body_fat_pct": _extract_val(comp.get("body_fat_pct", meas.get("body_fat_pct"))),
        "bmi": _extract_val(comp.get("bmi_kg_m2", meas.get("bmi"))),
        "total_body_water_l": _extract_val(
            comp.get("total_body_water_L", meas.get("total_body_water_l"))
        ),
        "intracellular_water_l": _extract_val(
            res.get("intracellular_water_L", meas.get("intracellular_water_l"))
        ),
        "extracellular_water_l": _extract_val(
            res.get("extracellular_water_L", meas.get("extracellular_water_l"))
        ),
        "ecw_ratio": _extract_val(
            res.get("extracellular_water_ratio", meas.get("ecw_ratio"))
        ),
        "protein_kg": _extract_val(comp.get("protein_kg", meas.get("protein_kg"))),
        "mineral_kg": _extract_val(comp.get("mineral_kg", meas.get("mineral_kg"))),
        "bone_mineral_kg": _extract_val(
            res.get("bone_mineral_content_kg", meas.get("bone_mineral_kg"))
        ),
        "body_cell_mass_kg": _extract_val(
            res.get("body_cell_mass_kg", meas.get("body_cell_mass_kg"))
        ),
        "bmr_kcal": _extract_val(
            res.get("basal_metabolic_rate_kcal", meas.get("bmr_kcal"))
        ),
        "visceral_fat_level": _extract_val(
            res.get("visceral_fat_level", meas.get("visceral_fat_level"))
        ),
        "waist_hip_ratio": _extract_val(
            res.get("waist_hip_ratio", meas.get("waist_hip_ratio"))
        ),
        "obesity_degree_pct": _extract_val(
            res.get("obesity_degree_pct", meas.get("obesity_degree_pct"))
        ),
        "arm_circumference_cm": _extract_val(
            res.get("arm_circumference_cm", meas.get("arm_circumference_cm"))
        ),
        "arm_muscle_circumference_cm": _extract_val(
            res.get("arm_muscle_circumference_cm", meas.get("arm_muscle_circumference_cm"))
        ),
        "smi": _extract_val(res.get("smi_kg_m2", meas.get("smi"))),
        "recommended_kcal": _extract_val(
            res.get("recommended_calorie_intake_kcal", meas.get("recommended_kcal"))
        ),
        "target_weight_kg": _extract_val(
            ctrl.get("target_weight_kg", meas.get("target_weight_kg"))
        ),
        "weight_control_kg": _extract_val(
            ctrl.get("weight_control_kg", meas.get("weight_control_kg"))
        ),
        "fat_control_kg": _extract_val(ctrl.get("fat_control_kg", meas.get("fat_control_kg"))),
        "muscle_control_kg": _extract_val(
            ctrl.get("muscle_control_kg", meas.get("muscle_control_kg"))
        ),
        "segments_json": segments or meas.get("segments_json"),
        "impedance_json": meas.get("bioimpedance_ohm") or meas.get("impedance_json"),
        "assessment_json": meas.get("assessment") or meas.get("assessment_json"),
        "images_json": meas.get("images") or meas.get("images_json"),
        "raw_json": meas,
    }


def sync_index_csv(
    csv_path: str = DEFAULT_INDEX_CSV,
    *,
    db_path: str | None = None,
) -> dict[str, Any]:
    """把 ``索引.csv`` 幂等同步进 ``media_assets`` 台账。"""
    if not os.path.isfile(csv_path):
        raise FileNotFoundError(f"索引文件不存在: {csv_path}")

    rows: list[dict[str, Any]] = []
    with open(csv_path, encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for rec in reader:
            md5 = str(rec.get("MD5") or rec.get("md5") or "").strip().lower()
            archive_path = str(rec.get("归档路径") or rec.get("archive_path") or "").strip()
            if not md5 or not archive_path:
                continue
            rows.append({
                "md5": md5,
                "archive_date": str(rec.get("归档日") or rec.get("archive_date") or "").strip() or None,
                "category": str(rec.get("分类") or rec.get("category") or "unknown").strip() or "unknown",
                "source": str(rec.get("来源") or rec.get("source") or "").strip() or None,
                "captured_at": str(rec.get("时间") or rec.get("captured_at") or "").strip() or None,
                "orig_path": str(rec.get("原路径") or rec.get("orig_path") or "").strip() or None,
                "archive_path": archive_path.replace("\\", "/"),
                "size_kb": _to_float(rec.get("大小KB") or rec.get("size_kb")),
            })

    with open_db(db_path or DB_PATH, init=True) as conn:
        def _do(c):
            for r in rows:
                upsert_media_asset(c, r)
            return len(rows)

        synced = write_transaction(conn, _do)

    return {"csv_path": csv_path, "synced": synced}


def sync_inbody_json(
    json_path: str = DEFAULT_INBODY_JSON,
    *,
    db_path: str | None = None,
) -> dict[str, Any]:
    """把 ``身体成分记录.json`` 幂等同步进 ``inbody_reports`` + ``body_metrics`` + ``media_assets``。"""
    if not os.path.isfile(json_path):
        raise FileNotFoundError(f"InBody 档案文件不存在: {json_path}")

    with open(json_path, encoding="utf-8") as f:
        doc = json.load(f)

    subject = doc.get("subject") if isinstance(doc, dict) else {}
    measurements = doc.get("measurements", []) if isinstance(doc, dict) else doc
    if not isinstance(measurements, list):
        raise ValueError("InBody JSON 格式错误：期望 measurements 列表")

    normalized = [_normalize_inbody_measurement(m, subject=subject) for m in measurements]

    with open_db(db_path or DB_PATH, init=True) as conn:
        def _do(c):
            reports_n = 0
            media_marked = 0
            for item, raw_meas in zip(normalized, measurements):
                upsert_inbody_report(c, item)
                reports_n += 1
                if item.get("date") and (
                    item.get("weight_kg") is not None or item.get("body_fat_pct") is not None
                ):
                    upsert_body_metrics(
                        c,
                        {
                            "date": item["date"],
                            "weight_kg": item.get("weight_kg"),
                            "body_fat_pct": item.get("body_fat_pct"),
                            "src": "scale",
                            "note": f"InBody ({item.get('device') or 'InBody'})",
                        },
                    )
                for img in raw_meas.get("images") or []:
                    md5 = str(img.get("md5") or "").strip().lower()
                    if md5 and mark_media_extracted(
                        c,
                        md5,
                        extracted_ver=SCHEMA_VERSION,
                        biz_date=item.get("date"),
                        category="inbody",
                    ):
                        media_marked += 1
            return {"reports": reports_n, "media_marked": media_marked}

        res = write_transaction(conn, _do)

    return {"json_path": json_path, **res}


def _coerce_daily_review(date_str: str, raw: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {"date": date_str}
    for k, v in raw.items():
        if k not in _ALLOWED_DAILY_FIELDS:
            continue
        if k in ("bedtime", "wake_time") and isinstance(v, str):
            out[k] = clock_to_minutes(v)
        else:
            out[k] = v
    return out


def ingest_structured_payload(
    payload: dict[str, Any] | list[dict[str, Any]],
    *,
    db_path: str | None = None,
    apply: bool = False,
    overwrite: bool = False,
) -> dict[str, Any]:
    """校验并可选写入由宿主 Agent 从照片提取出的结构化 JSON 数据包。"""
    records = payload if isinstance(payload, list) else [payload]
    if not records:
        raise ValueError("JSON 数据包为空")

    plan = {
        "apply": apply,
        "records": len(records),
        "daily_reviews": 0,
        "body_metrics": 0,
        "nutrition_items": 0,
        "app_usage": 0,
        "screen_hourly": 0,
        "cardio_rides": 0,
        "inbody_reports": 0,
        "media_updates": 0,
        "dates": [],
    }

    # 预校验
    validated: list[dict[str, Any]] = []
    for idx, rec in enumerate(records):
        if not isinstance(rec, dict):
            raise ValueError(f"第 {idx} 条记录不是 JSON 对象")
        date_str = str(rec.get("date") or "").strip()
        needs_date = any(
            rec.get(k) for k in (
                "daily_review", "body_metrics", "nutrition_items",
                "app_usage", "screen_hourly",
            )
        )
        if needs_date and not date_str:
            raise ValueError(f"第 {idx} 条记录包含按日数据，但缺少 date")
        if date_str and date_str not in plan["dates"]:
            plan["dates"].append(date_str)
        if rec.get("daily_review"):
            plan["daily_reviews"] += 1
        if rec.get("body_metrics"):
            plan["body_metrics"] += 1
        if rec.get("nutrition_items"):
            plan["nutrition_items"] += len(rec["nutrition_items"])
        if rec.get("app_usage"):
            plan["app_usage"] += len(rec["app_usage"])
        if rec.get("screen_hourly"):
            plan["screen_hourly"] += len(rec["screen_hourly"])
        if rec.get("cardio_rides"):
            plan["cardio_rides"] += len(rec["cardio_rides"])
        if rec.get("inbody_report"):
            plan["inbody_reports"] += 1
        if rec.get("media_updates"):
            plan["media_updates"] += len(rec["media_updates"])
        validated.append(rec)

    if not apply:
        return plan

    with open_db(db_path or DB_PATH, init=True) as conn:
        def _do(c):
            for rec in validated:
                date_str = str(rec.get("date") or "").strip()

                if rec.get("daily_review"):
                    row = _coerce_daily_review(date_str, rec["daily_review"])
                    upsert(c, row, overwrite=overwrite)

                if rec.get("body_metrics"):
                    bm = dict(rec["body_metrics"])
                    bm.setdefault("date", date_str)
                    bm.setdefault("src", "scale")
                    upsert_body_metrics(c, bm, overwrite=overwrite)

                if rec.get("nutrition_items"):
                    replace_nutrition_items(c, date_str, rec["nutrition_items"])

                if rec.get("app_usage"):
                    replace_app_usage(
                        c, date_str, rec["app_usage"], source_kind="screenshot",
                    )

                if rec.get("screen_hourly"):
                    upsert_screen_hourly(
                        c, date_str, rec["screen_hourly"], source_kind="screenshot",
                    )

                for ride in rec.get("cardio_rides") or []:
                    r = dict(ride)
                    if not r.get("date") and date_str:
                        r["date"] = date_str
                    upsert_cardio_ride(c, r, overwrite=overwrite)

                if rec.get("inbody_report"):
                    ib = _normalize_inbody_measurement(rec["inbody_report"])
                    upsert_inbody_report(c, ib, overwrite=overwrite)

                for mu in rec.get("media_updates") or []:
                    md5 = str(mu.get("md5") or "").strip().lower()
                    if not md5:
                        continue
                    ver = int(mu.get("extracted_ver") or SCHEMA_VERSION)
                    hit = mark_media_extracted(
                        c,
                        md5,
                        extracted_ver=ver,
                        biz_date=mu.get("biz_date") or (date_str or None),
                        category=mu.get("category"),
                        note=mu.get("note"),
                    )
                    if not hit and mu.get("archive_path"):
                        upsert_media_asset(
                            c,
                            {
                                "md5": md5,
                                "biz_date": mu.get("biz_date") or (date_str or None),
                                "category": mu.get("category") or "unknown",
                                "archive_path": mu["archive_path"],
                                "extracted_ver": ver,
                                "note": mu.get("note"),
                            },
                            overwrite_category=bool(mu.get("category")),
                        )
            return plan

        return write_transaction(conn, _do)


def _cmd_sync_index(args: argparse.Namespace) -> int:
    res = sync_index_csv(args.csv, db_path=args.db)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(f"已同步照片资产台账: {res['synced']} 条 ({res['csv_path']})")
    return 0


def _cmd_sync_inbody(args: argparse.Namespace) -> int:
    res = sync_inbody_json(args.file, db_path=args.db)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(
            f"已同步 InBody 报告: {res['reports']} 份，"
            f"标记关联照片: {res['media_marked']} 张 ({res['json_path']})"
        )
    return 0


def _cmd_pending(args: argparse.Namespace) -> int:
    with open_db(args.db or DB_PATH, init=True) as conn:
        rows = load_media_assets(
            conn,
            pending_below_ver=args.ver,
            category=args.category,
            since=args.since,
            limit=args.limit,
        )
    items = []
    for r in rows:
        d = dict(r)
        rel = d["archive_path"]
        d["abs_path"] = os.path.normpath(os.path.join(BASE_DIR, rel))
        items.append(d)
    if args.json:
        print(json.dumps(items, ensure_ascii=False, indent=2))
    else:
        print(f"待提取照片（extracted_ver < {args.ver}）: 共 {len(items)} 张")
        for it in items:
            dt = it.get("biz_date") or it.get("captured_at") or it.get("archive_date") or "-"
            print(f"  [{it['category']}] {dt} | {it['md5'][:8]} | {it['archive_path']}")
    return 0


def _cmd_ingest_json(args: argparse.Namespace) -> int:
    if args.path == "-":
        raw = sys.stdin.read()
    else:
        with open(args.path, encoding="utf-8") as f:
            raw = f.read()
    payload = json.loads(raw)
    res = ingest_structured_payload(
        payload,
        db_path=args.db,
        apply=args.apply,
        overwrite=args.overwrite,
    )
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        mode = "已写入" if res["apply"] else "预览 (dry-run，加 --apply 落库)"
        print(
            f"[{mode}] 记录={res['records']} 日期={','.join(res['dates']) or '-'} | "
            f"daily={res['daily_reviews']} body={res['body_metrics']} "
            f"nutrition={res['nutrition_items']} app={res['app_usage']} "
            f"hourly={res['screen_hourly']} rides={res['cardio_rides']} "
            f"inbody={res['inbody_reports']} media_updates={res['media_updates']}"
        )
    return 0


def _cmd_status(args: argparse.Namespace) -> int:
    with open_db(args.db or DB_PATH, init=True) as conn:
        summary = media_status_summary(conn, target_ver=args.ver)
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        print(
            f"照片资产台账（目标版本 v{summary['target_ver']}）："
            f"总计 {summary['media_total']} | 已提取 {summary['media_done']} | "
            f"待提取 {summary['media_pending']}"
        )
        for c in summary["by_category"]:
            print(f"  - {c['category']}: 总 {c['total']}（已提 {c['done']} / 待提 {c['pending']}）")
        tc = summary["table_counts"]
        print(
            "明细表行数："
            + " ".join(f"{k}={v}" for k, v in tc.items())
        )
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python -m review_tool media",
        description="照片资产台账与细粒度结构化明细入库（v21）",
    )
    sub = p.add_subparsers(dest="subcmd", required=True)

    p_idx = sub.add_parser("sync-index", help="把索引.csv 幂等同步进 media_assets")
    p_idx.add_argument("--csv", default=DEFAULT_INDEX_CSV, help="索引 CSV 路径")
    p_idx.add_argument("--db", default=None, help="数据库路径（默认 local/reviews.db）")
    p_idx.add_argument("--json", action="store_true")
    p_idx.set_defaults(func=_cmd_sync_index)

    p_ib = sub.add_parser("sync-inbody", help="把身体成分记录.json 同步进 inbody_reports")
    p_ib.add_argument("--file", default=DEFAULT_INBODY_JSON, help="InBody JSON 路径")
    p_ib.add_argument("--db", default=None)
    p_ib.add_argument("--json", action="store_true")
    p_ib.set_defaults(func=_cmd_sync_inbody)

    p_pen = sub.add_parser("pending", help="列出尚未按指定版本提取的历史照片")
    p_pen.add_argument("--ver", type=int, default=SCHEMA_VERSION, help="目标 schema 版本")
    p_pen.add_argument("--since", default=None, help="起始日期 YYYY-MM-DD")
    p_pen.add_argument("--category", default=None, help="按分类过滤")
    p_pen.add_argument("--limit", type=int, default=None, help="最多返回条数")
    p_pen.add_argument("--db", default=None)
    p_pen.add_argument("--json", action="store_true")
    p_pen.set_defaults(func=_cmd_pending)

    p_ing = sub.add_parser("ingest-json", help="把 Agent 从照片提取的 JSON 原子入库")
    p_ing.add_argument("path", help="JSON 文件路径，或 '-' 从 stdin 读取")
    p_ing.add_argument("--apply", action="store_true", help="真正写入数据库（默认 dry-run）")
    p_ing.add_argument("--overwrite", action="store_true", help="覆盖已有非空字段")
    p_ing.add_argument("--db", default=None)
    p_ing.add_argument("--json", action="store_true")
    p_ing.set_defaults(func=_cmd_ingest_json)

    p_st = sub.add_parser("status", help="查看照片资产台账与细粒度明细表统计")
    p_st.add_argument("--ver", type=int, default=SCHEMA_VERSION)
    p_st.add_argument("--db", default=None)
    p_st.add_argument("--json", action="store_true")
    p_st.set_defaults(func=_cmd_status)

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))

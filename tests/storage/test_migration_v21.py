"""Schema v21 迁移、照片资产台账与细粒度明细入库测试。"""
from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import unittest

from review_tool.pipeline.media_archive import (
    ingest_structured_payload,
    main as media_main,
    sync_inbody_json,
    sync_index_csv,
)
from review_tool.storage.app_usage_repo import load_app_usage
from review_tool.storage.db import (
    SCHEMA_VERSION,
    get_conn,
    init_db,
    load_body_metrics,
    load_nutrition_items,
    migrate,
    replace_nutrition_items,
    upsert,
)
from review_tool.storage.media_store import (
    load_cardio_rides,
    load_inbody_reports,
    load_media_assets,
    load_screen_hourly,
    media_status_summary,
)


class TestMigrationV21(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self._tmp.name, "test.db")

    def tearDown(self):
        self._tmp.cleanup()

    def test_fresh_init_has_v21_tables_and_columns(self):
        conn = init_db(self.db_path)
        try:
            ver = conn.execute("PRAGMA user_version").fetchone()[0]
            self.assertEqual(ver, SCHEMA_VERSION)
            self.assertGreaterEqual(ver, 21)

            tables = {
                r[0]
                for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
            }
            for tbl in ("screen_hourly", "cardio_rides", "inbody_reports", "media_assets"):
                self.assertIn(tbl, tables)

            dr_cols = {
                r[1] for r in conn.execute("PRAGMA table_info(daily_reviews)")
            }
            for col in (
                "light_sleep_pct", "rem_sleep_pct",
                "sleep_hr_avg", "sleep_spo2_avg", "sleep_resp_avg", "sleep_hrv_avg",
                "active_kcal", "active_min",
            ):
                self.assertIn(col, dr_cols)

            ni_cols = {
                r[1] for r in conn.execute("PRAGMA table_info(nutrition_items)")
            }
            self.assertIn("amount_text", ni_cols)
            self.assertIn("eaten_at", ni_cols)
        finally:
            conn.close()

    def test_upgrade_from_v20_is_idempotent(self):
        conn = get_conn(self.db_path)
        try:
            # 模拟 v20 老库（无 v21 列与四张新表）
            conn.execute(
                "CREATE TABLE daily_reviews (date TEXT PRIMARY KEY, sleep_h REAL, steps INTEGER)"
            )
            conn.execute(
                "CREATE TABLE nutrition_items ("
                "date TEXT NOT NULL, seq INTEGER NOT NULL, meal TEXT NOT NULL, "
                "item TEXT NOT NULL, kcal REAL, protein_g REAL, carb_g REAL, "
                "fat_g REAL, note TEXT, PRIMARY KEY (date, seq))"
            )
            conn.execute("INSERT INTO daily_reviews (date, sleep_h) VALUES ('2026-12-20', 7.5)")
            conn.execute("PRAGMA user_version = 20")
            conn.commit()

            r1 = migrate(conn)
            self.assertEqual(r1["version_before"], 20)
            self.assertEqual(r1["version_after"], SCHEMA_VERSION)
            self.assertTrue(r1["media_details_created"])

            # 再次运行完全幂等
            r2 = migrate(conn)
            self.assertFalse(r2["media_details_created"])

            # 原有数据无损
            row = conn.execute(
                "SELECT sleep_h FROM daily_reviews WHERE date='2026-12-20'"
            ).fetchone()
            self.assertEqual(row[0], 7.5)
        finally:
            conn.close()

    def test_nutrition_items_stores_amount_and_eaten_at(self):
        conn = init_db(self.db_path)
        try:
            replace_nutrition_items(
                conn,
                "2026-12-28",
                [
                    {
                        "meal": "lunch",
                        "item": "白米饭",
                        "kcal": 209,
                        "amount_text": "180.0克",
                        "eaten_at": "12:30",
                    },
                ],
            )
            rows = [dict(r) for r in load_nutrition_items(conn, date="2026-12-28")]
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["amount_text"], "180.0克")
            self.assertEqual(rows[0]["eaten_at"], "12:30")
        finally:
            conn.close()

    def test_sync_index_and_inbody_and_ingest_json(self):
        csv_path = os.path.join(self._tmp.name, "索引.csv")
        with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
            f.write(
                "归档日,分类,来源,时间,MD5,原路径,归档路径,大小KB\n"
                "2026-12,sleep,wechat,2026-12-30 09:53,aaa111,x,local/每日复盘/影像/sleep.jpg,120.5\n"
                "2026-12,inbody_land,wechat,2026-12-30 09:53,bbb222,x,local/每日复盘/影像/ride.jpg,220.0\n"
                "2026-12-31,inbody,local,,ccc333,,local/身体档案/影像/01.jpg,500.0\n"
            )

        res_idx = sync_index_csv(csv_path, db_path=self.db_path)
        self.assertEqual(res_idx["synced"], 3)

        inbody_path = os.path.join(self._tmp.name, "身体成分记录.json")
        with open(inbody_path, "w", encoding="utf-8") as f:
            json.dump(
                {
                    "subject": {"device": "InBody 570"},
                    "measurements": [
                        {
                            "measured_at": "2026-12-31 21:10",
                            "date": "2026-12-31",
                            "inbody_score": 71,
                            "composition": {
                                "weight_kg": {"value": 83.7, "ref": "53.4~72.2"},
                                "skeletal_muscle_mass_kg": 33.4,
                                "body_fat_mass_kg": 24.9,
                                "body_fat_pct": 29.8,
                                "bmi_kg_m2": 29.3,
                            },
                            "research": {
                                "basal_metabolic_rate_kcal": {"value": 1639},
                                "visceral_fat_level": {"value": 9},
                                "waist_hip_ratio": {"value": 0.93},
                                "extracellular_water_ratio": {"value": 0.369},
                            },
                            "muscle_balance": {"trunk": {"kg": 26.4, "pct": 101.9}},
                            "bioimpedance_ohm": {"50kHz": {"trunk": 23.3}},
                            "images": [{"file": "01.jpg", "md5": "ccc333"}],
                        }
                    ],
                },
                f,
                ensure_ascii=False,
            )

        res_ib = sync_inbody_json(inbody_path, db_path=self.db_path)
        self.assertEqual(res_ib["reports"], 1)
        self.assertEqual(res_ib["media_marked"], 1)

        # 预写入一天已有分数，验证 ingest-json 不会覆盖四维分
        conn = init_db(self.db_path)
        try:
            upsert(conn, {"date": "2026-12-26", "health_score": 8, "sleep_h": 6.42})
            conn.commit()
        finally:
            conn.close()

        payload = {
            "date": "2026-12-26",
            "daily_review": {
                "bedtime": "02:03",
                "deep_sleep_pct": 16,
                "light_sleep_pct": 62,
                "rem_sleep_pct": 22,
                "sleep_hr_avg": 69,
                "sleep_spo2_avg": 96,
                "sleep_resp_avg": 14,
                "sleep_hrv_avg": 43,
                "steps": 6611,
                "active_kcal": 405,
                "active_min": 35,
                "health_score": 1,  # 应被白名单过滤，不覆盖
            },
            "app_usage": [{"app_name": "抖音", "minutes": 263, "is_partial": 0}],
            "screen_hourly": [{"hour": 0, "minutes": 20}, {"hour": 23, "minutes": 22}],
            "cardio_rides": [
                {
                    "started_at": "2026-12-26 08:09:00",
                    "duration_sec": 974,
                    "distance_km": 3.9,
                    "kcal": 164,
                    "carbon_g": 191,
                    "saved_yuan": 47.6,
                    "platform": "meituan",
                    "raw_hash": "bbb222",
                }
            ],
            "media_updates": [
                {"md5": "aaa111", "biz_date": "2026-12-26", "category": "sleep"},
                {"md5": "bbb222", "biz_date": "2026-12-26", "category": "ride"},
            ],
        }

        # dry-run 不写库
        dry = ingest_structured_payload(payload, db_path=self.db_path, apply=False)
        self.assertFalse(dry["apply"])
        self.assertEqual(dry["cardio_rides"], 1)

        # apply 真正落库
        applied = ingest_structured_payload(payload, db_path=self.db_path, apply=True)
        self.assertTrue(applied["apply"])

        # 再次同步索引，不应把纠正后的 bbb222(ride) 冲回 inbody_land，也不应重置 extracted_ver
        sync_index_csv(csv_path, db_path=self.db_path)

        conn = get_conn(self.db_path)
        try:
            dr = dict(
                conn.execute(
                    "SELECT * FROM daily_reviews WHERE date='2026-12-26'"
                ).fetchone()
            )
            self.assertEqual(dr["health_score"], 8)  # 分数未受影响
            self.assertEqual(dr["bedtime"], 123)     # 02:03 -> 123 min
            self.assertEqual(dr["sleep_hrv_avg"], 43)
            self.assertEqual(dr["active_kcal"], 405)

            self.assertEqual(len(load_screen_hourly(conn, date="2026-12-26")), 2)
            self.assertEqual(len(load_cardio_rides(conn, date="2026-12-26")), 1)
            self.assertEqual(len(load_app_usage(conn, date="2026-12-26")), 1)
            self.assertEqual(len(load_inbody_reports(conn)), 1)
            self.assertEqual(len(load_body_metrics(conn)), 1)

            summary = media_status_summary(conn, target_ver=SCHEMA_VERSION)
            self.assertEqual(summary["media_total"], 3)
            self.assertEqual(summary["media_done"], 3)
            self.assertEqual(summary["media_pending"], 0)

            assets = {r["md5"]: dict(r) for r in load_media_assets(conn)}
            self.assertEqual(assets["bbb222"]["category"], "ride")
            self.assertEqual(assets["ccc333"]["extracted_ver"], SCHEMA_VERSION)
        finally:
            conn.close()

        # CLI status 入口冒烟
        rc = media_main(["status", "--db", self.db_path, "--json"])
        self.assertEqual(rc, 0)


if __name__ == "__main__":
    unittest.main()

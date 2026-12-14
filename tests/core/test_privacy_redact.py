"""P0.6: 发送前脱敏（手机/邮箱/身份证/词表/数值模糊）与误伤边界。"""
from __future__ import annotations

import unittest

from review_tool.core.privacy_redact import RedactRules, default_redact_rules, redact


class TestPhoneEmailId(unittest.TestCase):
    def test_redacts_mainland_mobile(self):
        rules = default_redact_rules()
        text = "联系我 13812345678 或 +86 13900001111"
        out = redact(text, rules)
        self.assertNotIn("13812345678", out)
        self.assertNotIn("13900001111", out)
        self.assertIn("[PHONE]", out)

    def test_redacts_mobile_with_separators(self):
        rules = default_redact_rules()
        out = redact("手机 138-1234-5678 / 138 1234 5678", rules)
        self.assertNotIn("138-1234-5678", out)
        self.assertNotIn("138 1234 5678", out)
        self.assertEqual(out.count("[PHONE]"), 2)

    def test_redacts_email(self):
        rules = default_redact_rules()
        out = redact("写信至 alice.smith+tag@Example.COM 谢谢", rules)
        self.assertNotIn("alice.smith+tag@Example.COM", out)
        self.assertIn("[EMAIL]", out)

    def test_redacts_id_card_18(self):
        rules = default_redact_rules()
        # 合成校验位示例（格式合法即可，非真实身份证）
        cid = "11010519491231002X"
        out = redact(f"证件 {cid} 已核验", rules)
        self.assertNotIn(cid, out)
        self.assertIn("[ID]", out)

    def test_redacts_id_card_15(self):
        rules = default_redact_rules()
        cid = "110105491231002"
        out = redact(f"旧证 {cid}", rules)
        self.assertNotIn(cid, out)
        self.assertIn("[ID]", out)


class TestFalsePositives(unittest.TestCase):
    def test_ordinary_numbers_not_phone(self):
        rules = default_redact_rules(fuzz_numbers=False)
        text = "订单号 12345678901，分数 61，清醒 2次，深睡 20%"
        out = redact(text, rules)
        self.assertEqual(out, text)  # 不以 1[3-9] 开头的 11 位不是手机号
        self.assertNotIn("[PHONE]", out)

    def test_short_digit_runs_untouched(self):
        rules = default_redact_rules(fuzz_numbers=False)
        text = "今日步数约 8000，睡眠 6小时4分钟，质量分 61"
        self.assertEqual(redact(text, rules), text)

    def test_date_not_treated_as_id(self):
        rules = default_redact_rules(fuzz_numbers=False)
        text = "日期 2026-12-14 与 2026年12月2日"
        out = redact(text, rules)
        self.assertEqual(out, text)
        self.assertNotIn("[ID]", out)


class TestTerms(unittest.TestCase):
    def test_term_replacement_longest_first(self):
        rules = default_redact_rules(terms=("张三丰", "张三"))
        out = redact("张三丰与张三同行", rules)
        self.assertNotIn("张三丰", out)
        self.assertNotIn("张三", out)
        self.assertEqual(out.count("[REDACTED]"), 2)

    def test_app_names_and_places(self):
        rules = default_redact_rules(terms=("王者荣耀", "微信", "陆家嘴"))
        out = redact("今晚在陆家嘴玩了王者荣耀和微信", rules)
        self.assertNotIn("王者荣耀", out)
        self.assertNotIn("微信", out)
        self.assertNotIn("陆家嘴", out)

    def test_empty_terms_noop(self):
        rules = default_redact_rules(terms=())
        self.assertEqual(redact("普通中文句子", rules), "普通中文句子")


class TestNumberFuzz(unittest.TestCase):
    def test_fuzz_by_digit_magnitude(self):
        rules = default_redact_rules(fuzz_numbers=True)
        out = redact("体重 72.5 kg，身高 168", rules)
        self.assertNotIn("72.5", out)
        self.assertNotIn("168", out)
        # 2 位 → 取整到 10；3 位 → 取整到 100
        self.assertIn("70", out)
        self.assertIn("200", out)  # 168 → 200（按最高位数量级）

    def test_fuzz_skips_single_digit_and_percent(self):
        rules = default_redact_rules(fuzz_numbers=True)
        text = "清醒 2 次，深睡占比 20%，质量分 9"
        out = redact(text, rules)
        self.assertIn("2", out)
        self.assertIn("20%", out)
        self.assertIn("9", out)

    def test_fuzz_preserves_iso_dates(self):
        rules = default_redact_rules(fuzz_numbers=True)
        text = "记录于 2026-12-14，体重 65.3"
        out = redact(text, rules)
        self.assertIn("2026-12-14", out)
        self.assertNotIn("65.3", out)
        self.assertIn("70", out)

    def test_fuzz_disabled(self):
        rules = default_redact_rules(fuzz_numbers=False)
        text = "体重 72.5"
        self.assertEqual(redact(text, rules), text)


class TestIdempotencyAndPurity(unittest.TestCase):
    def test_idempotent(self):
        rules = default_redact_rules(
            terms=("张三", "王者荣耀"),
            fuzz_numbers=True,
        )
        text = (
            "张三的手机 13812345678，邮箱 a@b.co，"
            "证 11010519491231002X，玩王者荣耀，体重 72.5，日期 2026-12-14"
        )
        once = redact(text, rules)
        twice = redact(once, rules)
        self.assertEqual(once, twice)

    def test_no_reversible_map_in_result(self):
        rules = default_redact_rules()
        phone = "13812345678"
        out = redact(f"tel {phone}", rules)
        self.assertNotIn(phone, out)
        # 结果仅占位符，调用方拿不到原值映射
        self.assertEqual(redact(f"tel {phone}", rules), out)

    def test_empty_and_non_str_guard(self):
        rules = default_redact_rules()
        self.assertEqual(redact("", rules), "")

    def test_custom_rules_disable_patterns(self):
        rules = RedactRules(
            replace_phone=False,
            replace_email=False,
            replace_id_card=False,
            terms=("秘密",),
            fuzz_numbers=False,
        )
        text = "秘密 13812345678 a@b.com"
        out = redact(text, rules)
        self.assertIn("13812345678", out)
        self.assertIn("a@b.com", out)
        self.assertNotIn("秘密", out)
        self.assertIn("[REDACTED]", out)

    def test_default_factory_defaults(self):
        rules = default_redact_rules()
        self.assertTrue(rules.replace_phone)
        self.assertTrue(rules.replace_email)
        self.assertTrue(rules.replace_id_card)
        self.assertTrue(rules.fuzz_numbers)
        self.assertEqual(rules.terms, ())


if __name__ == "__main__":
    unittest.main()

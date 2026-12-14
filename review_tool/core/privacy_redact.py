"""发送给第三方模型前的脱敏（纯函数，零 I/O）。

``redact(text, rules)``：手机号 / 邮箱 / 身份证号正则、词表替换、可选数值按位数取整。
幂等；**不**保留可逆映射。规则由调用方传入（本模块不读文件）。
"""
from __future__ import annotations

import math
import re
from collections.abc import Sequence
from dataclasses import dataclass

# 大陆手机：可选 +86 / 86 前缀，允许中间短横或空格分隔。
_PHONE_RE = re.compile(
    r"(?<!\d)(?:\+?86[\s-]?)?"
    r"(1[3-9]\d[\s-]?\d{4}[\s-]?\d{4})"
    r"(?!\d)"
)

_EMAIL_RE = re.compile(
    r"(?<![\w.+-])"
    r"([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})"
    r"(?![\w.-])"
)

# 18 位（含末位 X）或 15 位旧证；用粗粒度日期段降低误伤。
_ID18_RE = re.compile(
    r"(?<!\d)"
    r"([1-9]\d{5}"
    r"(?:19|20)\d{2}"
    r"(?:0[1-9]|1[0-2])"
    r"(?:0[1-9]|[12]\d|3[01])"
    r"\d{3}[\dXx])"
    r"(?!\d)"
)
_ID15_RE = re.compile(
    r"(?<!\d)"
    r"([1-9]\d{5}\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3})"
    r"(?!\d)"
)

# 保护 ISO 日期与常见中文日期，避免被数值模糊化。
_ISO_DATE_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")
_CN_DATE_RE = re.compile(r"(\d{4}年\d{1,2}月\d{1,2}日)")

# 一般数值（整数或小数）；排除紧跟 % 的百分比。
_NUMBER_RE = re.compile(
    r"(?<!\d)(?<!\[)(-?(?:\d+\.\d+|\d+))(?!%)(?!\d)(?![A-Za-z]*\])"
)

_PROTECT_PREFIX = "\x00DLPROT"
_PROTECT_SUFFIX = "\x00"


@dataclass(frozen=True)
class RedactRules:
    """脱敏规则（由调用方构造；core 不读文件）。"""

    replace_phone: bool = True
    replace_email: bool = True
    replace_id_card: bool = True
    terms: tuple[str, ...] = ()
    term_placeholder: str = "[REDACTED]"
    phone_placeholder: str = "[PHONE]"
    email_placeholder: str = "[EMAIL]"
    id_card_placeholder: str = "[ID]"
    fuzz_numbers: bool = False
    fuzz_min_integer_digits: int = 2


def default_redact_rules(
    *,
    terms: Sequence[str] = (),
    fuzz_numbers: bool = True,
    fuzz_min_integer_digits: int = 2,
    term_placeholder: str = "[REDACTED]",
) -> RedactRules:
    """合理默认：开启手机/邮箱/身份证，可选词表与数值模糊。"""
    cleaned = tuple(t for t in terms if isinstance(t, str) and t)
    return RedactRules(
        replace_phone=True,
        replace_email=True,
        replace_id_card=True,
        terms=cleaned,
        term_placeholder=term_placeholder,
        fuzz_numbers=bool(fuzz_numbers),
        fuzz_min_integer_digits=max(1, int(fuzz_min_integer_digits)),
    )


def redact(text: str, rules: RedactRules) -> str:
    """按 ``rules`` 脱敏 ``text``；幂等，不保留可逆映射。"""
    if not text:
        return ""
    if not isinstance(text, str):
        raise TypeError(f"text 须为 str，收到 {type(text).__name__}")
    if not isinstance(rules, RedactRules):
        raise TypeError("rules 须为 RedactRules")

    out = text

    if rules.replace_email:
        out = _EMAIL_RE.sub(rules.email_placeholder, out)
    if rules.replace_phone:
        out = _PHONE_RE.sub(rules.phone_placeholder, out)
    if rules.replace_id_card:
        out = _ID18_RE.sub(rules.id_card_placeholder, out)
        out = _ID15_RE.sub(rules.id_card_placeholder, out)

    if rules.terms:
        # 长词优先，避免短词先替换导致长词漏网。
        for term in sorted(set(rules.terms), key=len, reverse=True):
            if term:
                out = out.replace(term, rules.term_placeholder)

    if rules.fuzz_numbers:
        out = _fuzz_numbers(out, min_digits=rules.fuzz_min_integer_digits)

    return out


def _fuzz_numbers(text: str, *, min_digits: int) -> str:
    """对文本中的数值按整数位数取整到最高位数量级；保护日期。"""
    protected: list[str] = []

    def _stash(match: re.Match[str]) -> str:
        protected.append(match.group(1))
        return f"{_PROTECT_PREFIX}{len(protected) - 1}{_PROTECT_SUFFIX}"

    staged = _ISO_DATE_RE.sub(_stash, text)
    staged = _CN_DATE_RE.sub(_stash, staged)

    def _replace_num(match: re.Match[str]) -> str:
        raw = match.group(1)
        # 跳过保护槽位残留（理论上不会匹配到）
        if raw.startswith("-"):
            body = raw[1:]
            sign = -1
        else:
            body = raw
            sign = 1
        if not body or body.count(".") > 1:
            return raw
        try:
            value = float(raw)
        except ValueError:
            return raw
        if value == 0.0 or not math.isfinite(value):
            return raw
        abs_v = abs(value)
        int_part = int(abs_v)
        int_digits = len(str(int_part)) if int_part > 0 else 1
        if int_digits < min_digits:
            return raw
        magnitude = 10 ** (int_digits - 1)
        fuzzed = sign * int(round(abs_v / magnitude)) * magnitude
        if fuzzed == int(fuzzed):
            return str(int(fuzzed))
        return str(fuzzed)

    staged = _NUMBER_RE.sub(_replace_num, staged)

    for i, original in enumerate(protected):
        staged = staged.replace(f"{_PROTECT_PREFIX}{i}{_PROTECT_SUFFIX}", original)
    return staged

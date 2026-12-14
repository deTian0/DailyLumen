"""F2: 隐私合规静态守卫测试（确保 tests/fixtures 与 docs/ 不含真实密钥或敏感路径）。"""
from __future__ import annotations

import os
import re
import unittest

from review_tool.config import BASE_DIR

_REAL_TOKEN_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("ClickUp Token", re.compile(r"\bpk_\d{5,}_[A-Za-z0-9]{16,}\b")),
    ("OpenAI/DeepSeek Key", re.compile(r"\bsk-(?!dummy|test|fake|example|placeholder|xxxx|abcdefgh)[A-Za-z0-9]{20,}\b")),
    ("Private Key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
    ("Personal Obsidian Path", re.compile(r"D:\\Obsidian_data", re.I)),
)


class TestPrivacyCompliance(unittest.TestCase):
    def test_fixtures_and_docs_contain_no_real_tokens_or_personal_paths(self):
        scan_roots = [
            os.path.join(BASE_DIR, "tests", "fixtures"),
            os.path.join(BASE_DIR, "docs"),
        ]
        # audit_git_history.py 与 开源前隐私擦除计划.md 允许描述历史路径模式本身，其余文件严禁出现
        allow_personal_path_files = {"开源前隐私擦除计划.md"}
        for root in scan_roots:
            if not os.path.isdir(root):
                continue
            for dirpath, _dirs, files in os.walk(root):
                for fn in files:
                    if not fn.endswith((".md", ".json", ".env", ".txt", ".yml", ".yaml")):
                        continue
                    fp = os.path.join(dirpath, fn)
                    with open(fp, encoding="utf-8", errors="replace") as f:
                        text = f.read()
                    for label, pat in _REAL_TOKEN_PATTERNS:
                        if label == "Personal Obsidian Path" and fn in allow_personal_path_files:
                            continue
                        self.assertIsNone(
                            pat.search(text),
                            f"隐私守卫命中 {label}: {os.path.relpath(fp, BASE_DIR)}",
                        )


if __name__ == "__main__":
    unittest.main()

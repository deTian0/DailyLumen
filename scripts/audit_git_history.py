#!/usr/bin/env python3
"""F1: 只读 git 历史与工作区敏感内容审计脚本（只检查与报告，绝不改写 git 历史）。

用法:
    python scripts/audit_git_history.py [--max-commits 200]
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys

SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("ClickUp/Generic Token", re.compile(r"\bpk_\d+_[A-Za-z0-9]{16,}\b")),
    ("OpenAI/DeepSeek Key", re.compile(r"\bsk-(?!dummy|test|fake|example|placeholder|xxxx|abcdefgh)[A-Za-z0-9]{20,}\b")),
    ("Private Key Header", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
)

SENSITIVE_PATH_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"docs/就诊时间线"),
    re.compile(r"docs/痒日记"),
    re.compile(r"(^|/)local/\.env$"),
)


def audit_history(*, max_commits: int = 200) -> list[dict[str, str]]:
    """只读扫描 git 历史文件列表与 diff 中的常见密钥模式。"""
    findings: list[dict[str, str]] = []
    files_out = subprocess.run(
        ["git", "log", f"-n{max_commits}", "--name-only", "--pretty=format:COMMIT:%H"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
    )
    cur_commit = ""
    for line in files_out.stdout.splitlines():
        if line.startswith("COMMIT:"):
            cur_commit = line.split(":", 1)[1][:8]
            continue
        path = line.strip()
        if not path:
            continue
        for pat in SENSITIVE_PATH_PATTERNS:
            if pat.search(path):
                findings.append({"commit": cur_commit, "kind": "sensitive_path", "detail": path})

    diff_out = subprocess.run(
        ["git", "log", f"-n{max_commits}", "-p", "--unified=0"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
    )
    cur_commit = ""
    for line in diff_out.stdout.splitlines():
        if line.startswith("commit "):
            cur_commit = line.split()[1][:8]
            continue
        if not line.startswith("+") or line.startswith("+++"):
            continue
        for label, pat in SECRET_PATTERNS:
            if pat.search(line):
                findings.append({"commit": cur_commit, "kind": label, "detail": "<redacted-match>"})
    return findings


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="只读审计 git 历史敏感路径与密钥模式")
    ap.add_argument("--max-commits", type=int, default=200)
    args = ap.parse_args(argv)
    findings = audit_history(max_commits=args.max_commits)
    if not findings:
        print(f"OK: 最近 {args.max_commits} 次提交未发现敏感路径或真实密钥模式。")
        return 0
    print(f"ALERT: 发现 {len(findings)} 处疑似敏感项（只读报告，未改写历史）：", file=sys.stderr)
    for f in findings[:30]:
        print(f"  - [{f['commit']}] {f['kind']}: {f['detail']}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())

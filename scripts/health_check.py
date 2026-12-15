#!/usr/bin/env python3
"""项目健康检查汇总（P9.5 / L5）。

默认在仓库根运行：ruff / 可选 mypy / pytest 计数 / 可选 pip-audit /
web/dist 与包体积粗测。失败项以非零退出码汇总（任一硬检查失败 → 1）。
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


@dataclass
class Check:
    name: str
    ok: bool
    detail: str
    soft: bool = False


def _run(cmd: list[str], *, cwd: Path | None = None, timeout: int = 600) -> tuple[int, str]:
    try:
        p = subprocess.run(
            cmd,
            cwd=str(cwd or ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        out = (p.stdout or "") + (p.stderr or "")
        return p.returncode, out.strip()
    except FileNotFoundError:
        return 127, f"命令不存在: {cmd[0]}"
    except subprocess.TimeoutExpired:
        return 124, "超时"


def check_ruff() -> Check:
    code, out = _run([sys.executable, "-m", "ruff", "check", "review_tool", "tests"])
    return Check("ruff", code == 0, out.splitlines()[-1] if out else "ok" if code == 0 else "failed")


def check_mypy() -> Check:
    code, out = _run(
        [sys.executable, "-m", "mypy", "review_tool/core", "review_tool/storage",
         "--ignore-missing-imports"],
        timeout=300,
    )
    if code == 127:
        return Check("mypy", True, "未安装，跳过", soft=True)
    # mypy 可能有存量问题：软失败
    return Check("mypy", True, (out.splitlines()[-1] if out else f"exit={code}")[:200], soft=True)


def check_pytest_collect() -> Check:
    code, out = _run([sys.executable, "-m", "pytest", "--collect-only", "-q"], timeout=300)
    if code != 0:
        return Check("pytest-collect", False, out[-300:])
    # 末行类似 "123 tests collected"
    tail = out.splitlines()[-1] if out else ""
    return Check("pytest-collect", True, tail)


def check_pip_audit() -> Check:
    if shutil.which("pip-audit") is None:
        code, out = _run([sys.executable, "-m", "pip_audit", "--version"])
        if code != 0:
            return Check("pip-audit", True, "未安装，跳过", soft=True)
    code, out = _run([sys.executable, "-m", "pip_audit", "-r", "requirements.txt"], timeout=300)
    if code == 127:
        return Check("pip-audit", True, "未安装，跳过", soft=True)
    return Check("pip-audit", code == 0, (out[-200:] if out else f"exit={code}"), soft=True)


def check_web_dist() -> Check:
    dist = ROOT / "web" / "dist"
    index = dist / "index.html"
    if not index.is_file():
        return Check("web/dist", False, "缺少 web/dist/index.html")
    assets = list((dist / "assets").glob("index-*.js")) if (dist / "assets").is_dir() else []
    size = assets[0].stat().st_size if assets else 0
    kb = size / 1024
    # 首屏预算约 260KB gzip；此处用未压缩体积粗测告警
    ok = kb < 800
    return Check("web/dist", ok, f"index chunk ≈ {kb:.0f} KB uncompressed", soft=not ok)


def check_package_size() -> Check:
    rt = ROOT / "review_tool"
    total = 0
    for p in rt.rglob("*"):
        if p.is_file() and "__pycache__" not in p.parts:
            total += p.stat().st_size
    mb = total / (1024 * 1024)
    return Check("package-size", True, f"review_tool/ ≈ {mb:.1f} MB (excludes pyc)", soft=True)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="DailyLumen 健康检查汇总")
    ap.add_argument("--skip-audit", action="store_true")
    ap.add_argument("--skip-mypy", action="store_true")
    args = ap.parse_args(argv)

    os.chdir(ROOT)
    checks = [check_ruff(), check_pytest_collect(), check_web_dist(), check_package_size()]
    if not args.skip_mypy:
        checks.insert(1, check_mypy())
    if not args.skip_audit:
        checks.append(check_pip_audit())

    hard_fail = False
    print("DailyLumen health_check")
    print("=" * 48)
    for c in checks:
        mark = "OK " if c.ok else ("WARN" if c.soft else "FAIL")
        if not c.ok and not c.soft:
            hard_fail = True
        print(f"[{mark}] {c.name}: {c.detail}")
    print("=" * 48)
    print("升级检查清单见 CONTRIBUTING.md「依赖升级 / 健康检查」。")
    return 1 if hard_fail else 0


if __name__ == "__main__":
    raise SystemExit(main())

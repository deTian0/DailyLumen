"""DailyLumen 统一命令行入口。

用法:
    python -m review_tool new-day    [YYYY-MM-DD] [--force]
    python -m review_tool ingest     [路径.md] [--overwrite]
    python -m review_tool week       [ISO周] [--json] [--write] [--force] [--check] [--polish]
    python -m review_tool month      [YYYYMM] [--json] [--write] [--force] [--check] [--polish]
    python -m review_tool ai-context [YYYY-MM-DD]
    python -m review_tool llm-review [YYYY-MM-DD] [--write] [--dry-run] [--diff] [--stdout]
    python -m review_tool llm-vision --image PATH [--image ...] --date D [--kind …] [--write] [--diff]
    python -m review_tool llm-day --image PATH [--image ...] --date D [--kind …] [--review] [--write] [--archive-inbox] [--diff]
    python -m review_tool llm-finalize [YYYY-MM-DD] [--write] [--dry-run] [--diff]
    python -m review_tool inbox-archive --date D --file PATH [--write]
    python -m review_tool import-history [--check] [--src DIR]
    python -m review_tool clickup    [YYYY-MM-DD] [--out DIR] [--stdout] [--list ID] [--with-habits]
    python -m review_tool clickup-push [YYYY-MM-DD] [--apply] [--dry-run] [--list ID]
    python -m review_tool clickup-task (--create|--status|--comment) [--apply]
    python -m review_tool keepstrong [--date D] [--write] [--ingest] [--stdout]
    python -m review_tool doctor     # 含收工摘要 + 今日红绿灯
    python -m review_tool day-help   [YYYY-MM-DD] [--mode …]  # 一日三步 + 可复制命令
    python -m review_tool body       [--json]
    python -m review_tool coach      [YYYY-MM-DD] [--json]
    python -m review_tool habits     [--json] [--sync ...]
    python -m review_tool daily-pull [--date YYYY-MM-DD] [--apply]
    python -m review_tool promise-draft [--date YYYY-MM-DD] [--stdout]
    python -m review_tool three-things-draft [--date YYYY-MM-DD] [--stdout]
    python -m review_tool improve-draft [--date YYYY-MM-DD] [--stdout]
    python -m review_tool finalize [--date YYYY-MM-DD] [--apply]
    python -m review_tool week-done [ISO周] [--json]
    python -m review_tool nutrition  [YYYY-MM-DD] [--json]
    python -m review_tool tutor      [YYYY-MM-DD] [--json]
    python -m review_tool path       list|show|next|check|new|sync-weread … [--json]
    python -m review_tool steward    --slot morning|evening|week […]
    python -m review_tool fuse
    python -m review_tool sync-docs  [--check]
    python -m review_tool recompute-scores [--apply] [--db PATH]
    python -m review_tool export     [--format csv|json] [--out DIR] [--stdout]
    python -m review_tool mirror     [--apply] [--src DIR] [--target DIR] [--no-prune] [--force]
    python -m review_tool chart      [--type body|training|nutrition|all] [--out DIR] [--stdout]
    python -m review_tool correlate  [--json] [--min-samples N]
    python -m review_tool serve      [--host H] [--port P] [--dist DIR] [--enable-write]
    python -m review_tool version

任意子命令加 ``-h`` 可查看该项用法。
被 ``config.FEATURES`` 关掉的命令会在帮助里标注「（已关闭）」，当前默认关闭 ``new-day``。

设计（v1.4.1 起）
----------------
本模块**只做路由，不重复定义子命令参数**。此前顶层 argparse 与各模块的
``main(argv)`` 各写一遍参数，再由顶层把解析结果「翻译」回 argv —— 一旦两边
不同步，新增的参数会被顶层吞掉（模块收不到、也不报错，属静默丢参）。

现在参数只有一处来源：各模块自己的 ``main(argv)``。因此

    python -m review_tool  ingest --overwrite
    python -m review_tool.ingest --overwrite

行为完全一致；`ROUTES` 里的一行用法既是 `-h` 输出，也是 README 的对齐来源。
"""
from __future__ import annotations

import difflib
import importlib
import sys
from collections.abc import Callable

from . import __version__


def _lazy(module: str, attr: str = "main") -> Callable[[list[str]], int]:
    """惰性加载子命令入口，避免启动时导入全部 40+ 模块。"""
    def _runner(rest: list[str]) -> int:
        mod = importlib.import_module(module, package=__package__)
        return getattr(mod, attr)(rest)
    _runner.__name__ = f"{module.rsplit('.', 1)[-1]}_{attr}"
    return _runner


def ensure_utf8_stdio() -> None:
    """尽量把 stdout/stderr 固定为 UTF-8（Windows GBK 控台防炸）。

    对已关闭 / 非 TTY / 不支持 ``reconfigure`` 的流静默跳过，不改变行为。
    """
    for stream in (sys.stdout, sys.stderr):
        reconf = getattr(stream, "reconfigure", None)
        if not callable(reconf):
            continue
        try:
            reconf(encoding="utf-8", errors="replace")
        except (OSError, ValueError, AttributeError):
            # 管道重定向 / 冻结流等场景：保持原编码，靠渲染层 ASCII 降级兜底
            pass


def _week(rest: list[str]) -> int:
    from .reports.analyze import main as analyze_main

    return analyze_main(["week", *rest])


def _month(rest: list[str]) -> int:
    from .reports.analyze import main as analyze_main

    return analyze_main(["month", *rest])


def _serve(rest: list[str]) -> int:
    # 延迟导入：api.serve 内部才按需加载 fastapi/uvicorn（optional extra web）
    from .api.serve import main as serve_main

    return serve_main(rest)


def _version(_rest: list[str]) -> int:
    print(__version__)
    return 0


# 子命令 -> (处理函数, 一行用法)。顺序即帮助里的顺序。
ROUTES: dict[str, tuple[Callable[[list[str]], int], str]] = {
    "new-day": (_lazy(".pipeline.new_day"), "new-day [YYYY-MM-DD] [--force]"),
    "ingest": (
        _lazy(".pipeline.ingest"),
        "ingest [路径.md] [--overwrite] [--prune-tracks] [--allow-ai-draft] [--mirror]"),
    "week": (
        _week,
        "week [ISO周] [--json] [--write] [--force] [--check] [--polish]"),
    "week-done": (
        _lazy(".reports.week_done"), "week-done [ISO周] [--json]"),
    "month": (
        _month,
        "month [YYYYMM] [--json] [--write] [--force] [--check] [--deep] [--polish]"),
    "finance": (
        _lazy(".reports.finance"),
        "finance import|monthly|snapshot|budget|year|networth|diet …"),
    "ai-context": (_lazy(".reports.ai_review"), "ai-context [YYYY-MM-DD]"),
    "llm-review": (
        _lazy(".reports.llm_review"),
        "llm-review [YYYY-MM-DD] [--write] [--dry-run] [--diff] [--stdout] [--md PATH]"),
    "llm-vision": (
        _lazy(".pipeline.vision_intake"),
        "llm-vision --image PATH [--image ...] --date D "
        "[--kind auto|diet|sleep|screen] [--write] [--diff] [--dry-run]"),
    "llm-day": (
        _lazy(".reports.llm_day"),
        "llm-day --image PATH [--image ...] --date D "
        "[--kind auto|diet|sleep|screen] [--review] [--write] "
        "[--archive-inbox] [--diff] [--dry-run]"),
    "llm-finalize": (
        _lazy(".reports.llm_finalize"),
        "llm-finalize [YYYY-MM-DD] [--write] [--dry-run] [--diff] [--md PATH]"),
    "inbox-archive": (
        _lazy(".pipeline.inbox_archive"),
        "inbox-archive --date D --file PATH [--file ...] [--write] [--dry-run]"),
    "import": (
        _lazy(".pipeline.import_cmd"),
        "import [--dir DIR] [--yes] [--dry-run] [--watch] [--json] [--db PATH]"),
    "import-history": (
        _lazy(".pipeline.import_history"), "import-history [--check] [--src DIR]"),
    "clickup": (
        _lazy(".pipeline.clickup"),
        "clickup [YYYY-MM-DD] [--out DIR] [--stdout] [--list ID] [--with-habits] [--no-fillin]"),
    "clickup-fillin": (
        _lazy(".pipeline.clickup_fillin"),
        "clickup-fillin [YYYY-MM-DD] [--apply] [--dry-run]"),
    "clickup-push": (
        _lazy(".pipeline.clickup_sync"),
        "clickup-push [YYYY-MM-DD] [--apply] [--dry-run] [--list ID]"),
    "clickup-habit": (
        _lazy(".pipeline.clickup_habit"),
        "clickup-habit --habit lianlian [--date D] [--apply|--yes] [--stdout]"),
    "clickup-task": (
        _lazy(".pipeline.clickup_task"),
        "clickup-task (--create NAME | --status ID S | --comment ID TEXT) [--list ID] [--apply]"),
    "clickup-pull": (
        _lazy(".pipeline.clickup_pull"),
        "clickup-pull [--days N] [--list ID] [--dry-run]"),
    "clickup-done": (
        _lazy(".reports.clickup_done"),
        "clickup-done [YYYY-MM-DD] [结束日期] [--json]"),
    "keepstrong": (
        _lazy(".pipeline.keepstrong"),
        "keepstrong [--date D] [--write] [--ingest] | --action-history/--templates | "
        "--set-weight/--create-template/--plan-command --yes"),
    "doctor": (_lazy(".reports.doctor"), "doctor [--brief] [--json] [--date YYYY-MM-DD] [--fix]"),
    "day-help": (
        _lazy(".reports.day_help"),
        "day-help [YYYY-MM-DD] [--date D] [--mode workbuddy|deepseek]"),
    "finalize": (
        _lazy(".reports.finalize"),
        "finalize [--date YYYY-MM-DD] [--apply]"),
    "body": (_lazy(".reports.body"), "body [--json]"),
    "coach": (_lazy(".reports.coach"), "coach [YYYY-MM-DD] [--json]"),
    "habits": (
        _lazy(".reports.habits"),
        "habits [--json] [--sync [YYYY-MM-DD [YYYY-MM-DD]] [--dry-run]]"),
    "daily-pull": (_lazy(".pipeline.daily_pull"), "daily-pull [--date YYYY-MM-DD] [--apply]"),
    "promise-draft": (
        _lazy(".pipeline.promise_draft"),
        "promise-draft [--date YYYY-MM-DD] [--stdout] [--out DIR]"),
    "three-things-draft": (
        _lazy(".pipeline.three_things_draft"),
        "three-things-draft [--date YYYY-MM-DD] [--stdout] [--out DIR]"),
    "improve-draft": (
        _lazy(".reports.improve_draft"),
        "improve-draft [--date YYYY-MM-DD] [--stdout] [--out DIR]"),
    "nutrition": (_lazy(".reports.nutrition"), "nutrition [YYYY-MM-DD] [--json]"),
    "promises": (
        _lazy(".reports.promises"), "promises [起始日期] [结束日期] [--json]"),
    "tutor": (_lazy(".reports.tutor"), "tutor [YYYY-MM-DD] [--json] [--paths|--no-paths]"),
    "path": (
        _lazy(".reports.path"),
        "path list|show|next|check|new|sync-weread|quiz|review-draft|stats|cards … [--json]"),
    "steward": (
        _lazy(".reports.steward"),
        "steward --slot morning|evening|week [日期|ISO周] [--json] [--todo TEXT]"),
    "fuse": (_lazy(".reports.fuse"), "fuse"),
    "sync-docs": (_lazy(".pipeline.sync_docs"), "sync-docs [--check]"),
    "recompute-scores": (
        _lazy(".reports.recompute"), "recompute-scores [--apply] [--db PATH]"),
    "export": (_lazy(".pipeline.export"), "export [--format csv|json] [--out DIR] [--stdout]"),
    "mirror": (
        _lazy(".pipeline.mirror"),
        "mirror [--apply] [--src DIR] [--target DIR] [--no-prune] [--force]"),
    "media": (
        _lazy(".pipeline.media_archive"),
        "media sync-index|sync-inbody|pending|ingest-json|status … [--json]"),

    "stats": (_lazy(".reports.stats"), "stats [--json]"),
    "chart": (
        _lazy(".reports.chart"),
        "chart [--type body|training|nutrition|all] [--out DIR] [--stdout]"),
    "correlate": (
        _lazy(".reports.correlate"), "correlate [--json] [--min-samples N] [--month YYYYMM]"),
    "levers": (
        _lazy(".reports.levers"),
        "levers [--target energy|work|system] [--days 180] [--json]"),
    "search": (
        _lazy(".reports.search"),
        "search [--rebuild | <关键词>] [--from D] [--to D] [--json]"),
    "themes": (
        _lazy(".reports.themes"),
        "themes [--patterns] [--days N] [--end YYYY-MM-DD] [--json] [--polish]"),
    "weread-notes": (
        _lazy(".pipeline.weread_notes"),
        "weread-notes --export [--out DIR] [--delay 0.15] [--json]"),
    "serve": (
        _serve, "serve [--host H] [--port P] [--dist DIR] [--enable-write]"),
    "backup": (
        _lazy(".pipeline.backup_cli", "main_backup"),
        "backup [--db PATH] [--out DIR] [--source LABEL] [--keep-recent N] [--list] [--encrypt]"),
    "restore": (
        _lazy(".pipeline.backup_cli", "main_restore"),
        "restore <backup.db|.db.enc> [--db PATH] [--backup-dir DIR] --yes"),
    "migrate": (
        _lazy(".pipeline.migrate_cli"),
        "migrate [--dry-run] [--db PATH] [--backup-dir DIR] [--verbose]"),
    "quick-entry": (
        _lazy(".pipeline.quick_entry"),
        "quick-entry TEXT [--date YYYY-MM-DD] [--md PATH] [--write]"),
    "remind": (
        _lazy(".pipeline.remind"),
        "remind [--date YYYY-MM-DD] [--force] [--dry-run] [--db PATH]"),
    "review-year": (
        _lazy(".reports.period_review", "main_year"),
        "review-year <YYYY> [--whitepaper] [--write] [--out PATH] [--stdout]"),
    "persona": (
        _lazy(".reports.persona"),
        "persona [--days 90] [--write] [--out PATH] [--json]"),
    "review-quarter": (
        _lazy(".reports.period_review", "main_quarter"),
        "review-quarter <YYYYQN> [--out PATH] [--stdout]"),
    "version": (_version, "version"),
}


def disabled_commands() -> set[str]:
    """当前被 ``config.FEATURES`` / ``INTEGRATIONS`` 关掉的子命令名（``usage()`` 标注用）。

    与各模块的闸门读的是**同一份配置**，所以不会出现「帮助里说开着、一跑却拒绝」
    （或反过来）这种两处口径打架的情况。新增开关时在这里加一行即可。
    """
    from .integrations.flags import is_enabled as _integration_enabled
    from .pipeline.new_day import is_enabled as _new_day_enabled

    off: set[str] = set()
    if not _new_day_enabled():
        off.add("new-day")
    if not _integration_enabled("clickup"):
        off.update({
            "clickup", "clickup-push", "clickup-habit",
            "clickup-pull", "clickup-task", "clickup-fillin",
        })
    if not _integration_enabled("keepstrong"):
        off.add("keepstrong")
    if not _integration_enabled("deepseek"):
        off.update({"llm-review", "llm-vision", "llm-day"})
    return off


_USAGE_GROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("日常闭环", (
        "day-help", "steward", "daily-pull", "quick-entry", "remind", "ingest",
        "finalize", "doctor", "llm-day", "llm-vision", "llm-review", "llm-finalize",
        "inbox-archive", "new-day",
    )),
    ("采集与同步", (
        "clickup", "clickup-fillin", "clickup-push", "clickup-habit",
        "clickup-task", "clickup-pull", "clickup-done", "keepstrong",
        "import", "media", "promise-draft", "three-things-draft", "improve-draft", "mirror",
    )),
    ("复盘与分析", (
        "week", "week-done", "month", "finance", "review-quarter", "review-year", "persona",
        "ai-context", "body", "coach", "habits", "nutrition", "promises",
        "tutor", "fuse", "stats", "chart", "correlate", "levers", "search", "themes", "weread-notes",
    )),
    ("维护与服务", (
        "serve", "backup", "restore", "migrate", "sync-docs", "recompute-scores",
        "export", "import-history", "version",
    )),
)


def usage() -> str:
    """顶层帮助：按日常场景分组列出所有子命令的一行用法，并标注已被关掉的命令。"""
    off = disabled_commands()
    lines = ["DailyLumen · 每日复盘系统", "",
             "用法: python -m review_tool <子命令> [参数]"]
    listed: set[str] = set()
    for title, names in _USAGE_GROUPS:
        group_cmds = [n for n in names if n in ROUTES]
        if not group_cmds:
            continue
        lines += ["", f"[{title}]"]
        for name in group_cmds:
            listed.add(name)
            _, u = ROUTES[name]
            lines.append(f"  {u}" + ("（已关闭）" if name in off else ""))
    extra = [n for n in ROUTES if n not in listed]
    if extra:
        lines += ["", "[其它]"]
        for name in extra:
            _, u = ROUTES[name]
            lines.append(f"  {u}" + ("（已关闭）" if name in off else ""))
    lines += ["", "子命令加 -h 查看该项用法。"]
    if off:
        lines += [
            f"（已关闭）的命令默认不执行，开关在 config.FEATURES / "
            f"config.INTEGRATIONS（当前关闭：{'、'.join(sorted(off))}）。"
        ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ensure_utf8_stdio()
    argv = list(sys.argv[1:]) if argv is None else list(argv)

    if not argv:
        print(usage())
        return 1
    if argv[0] in ("-h", "--help", "help"):
        print(usage())
        return 0
    if argv[0] in ("-v", "--version"):
        print(__version__)
        return 0

    cmd, rest = argv[0], argv[1:]
    route = ROUTES.get(cmd)
    if route is None:
        print(f"未知子命令: {cmd}", file=sys.stderr)
        suggestions = difflib.get_close_matches(cmd, list(ROUTES), n=3, cutoff=0.5)
        if suggestions:
            print(f"你是想输入: {', '.join(suggestions)} ?", file=sys.stderr)
        print("运行 `python -m review_tool -h` 查看全部子命令。", file=sys.stderr)
        return 2

    fn, usage_line = route
    # 子命令 -h 由本层统一拦截：模块不一定有 argparse，直接放行可能被当成
    # 普通参数而触发真实执行（例如 `ingest -h` 会真的扫描全库）。
    if rest and rest[0] in ("-h", "--help"):
        print(f"用法: python -m review_tool {usage_line}")
        return 0

    return fn(rest)


if __name__ == "__main__":
    raise SystemExit(main())

"""ClickUp 主观填充卡建卡 CLI（v1.108.0）。

用法::

    python -m review_tool clickup-fillin [YYYY-MM-DD] [--apply] [--dry-run]

口径（写死）
------------
1. **默认 dry-run**；显式 ``--apply`` 才发网写；写后 GET 回读确认。
2. **幂等**：同日同名任务已存在则跳过（不覆盖用户已填的 description）。
3. 只建一张空模板卡（六字段 `key: value`），⛔ 不写库、不参与评分；
   与 ``clickup`` 采集侧的分工是「建卡 → 用户填 → 采集进素材」。
4. 未配置 ``LIST_FILLIN`` = 友好提示退出码 2，不静默指向错 list。
5. 关 ``INTEGRATION_CLICKUP`` 时不发网。

退出码：0 = 成功 / dry-run；1 = 网络或回读失败；2 = 用法 / 凭据 / 集成关闭。
"""
from __future__ import annotations

import datetime
import sys
import urllib.error

from ..config import (
    CLICKUP_TIMEOUT_S,
    CLICKUP_TZ_HOURS,
    FILLIN_TASK_PREFIX,
    FILLIN_TEMPLATE_KEYS,
    LIST_FILLIN,
)
from ..integrations.clickup import Client, CredError, load_creds
from ..integrations.flags import IntegrationDisabled, require_enabled

USAGE = "clickup-fillin [YYYY-MM-DD] [--apply] [--dry-run]"

TEMPLATE = "".join(f"{k}: \n" for k in FILLIN_TEMPLATE_KEYS)


def task_name(day: str) -> str:
    return f"{FILLIN_TASK_PREFIX} {day}"


def _day_ms(day: str) -> int:
    """东八区当日 00:00 → Unix 毫秒（ClickUp 全天 due，按日对齐）。"""
    tz = datetime.timezone(datetime.timedelta(hours=CLICKUP_TZ_HOURS))
    return int(datetime.datetime.fromisoformat(day).replace(tzinfo=tz).timestamp() * 1000)


def run(day: str, *, apply: bool, key: str, client: Client | None = None,
        timeout: float = CLICKUP_TIMEOUT_S) -> tuple[int, str]:
    """建当日填充卡；返回 ``(rc, message)``。"""
    name = task_name(day)
    if not apply:
        return 0, (
            f"[dry-run] 将在「每日填充卡」list={LIST_FILLIN} 建「{name}」\n"
            f"description 模板：\n{TEMPLATE}加 --apply 才真写。"
        )
    cu = client or Client(key, timeout=timeout)
    try:
        existing = cu.list_tasks(LIST_FILLIN)
        hit = [t for t in existing if (t.get("name") or "").strip() == name]
        if hit:
            return 0, f"已存在「{name}」（id={hit[0].get('id')}），跳过，不覆盖已填内容。"
        created = cu.create_task(
            LIST_FILLIN, name, description=TEMPLATE,
            start_date=_day_ms(day), due_date=_day_ms(day),
            start_date_time=False, due_date_time=False,
        )
        tid = str(created.get("id") or "")
        got = cu.get_task(tid) if tid else {}
        if (got.get("name") or "").strip() != name:
            return 1, f"回读名不一致：请求 {name!r}，回读 {(got.get('name') or '')!r}（id={tid}）"
    except urllib.error.HTTPError as e:
        return 1, f"回写失败: HTTP {getattr(e, 'code', '?')}"
    except urllib.error.URLError as e:
        return 1, f"回写失败: 网络不可达 —— {e.reason}"
    return 0, f"已建「{name}」（id={tid}），description 已 GET 回读确认。"


def _parse(argv: list[str]) -> tuple[str, bool]:
    day, apply = "", False
    for a in argv:
        if a in ("-h", "--help"):
            raise ValueError("__help__")
        if a == "--apply":
            apply = True
        elif a == "--dry-run":
            apply = False
        elif a.startswith("-"):
            raise ValueError(f"未知参数: {a}")
        elif not day:
            try:
                datetime.date.fromisoformat(a)
            except ValueError:
                raise ValueError(f"日期格式应为 YYYY-MM-DD，收到: {a}") from None
            day = a
        else:
            raise ValueError(f"多余的参数: {a}")
    return day or datetime.date.today().isoformat(), apply


def main(argv: list[str] | None = None, *, client: Client | None = None) -> int:
    argv = list(sys.argv[1:]) if argv is None else list(argv)
    try:
        day, apply = _parse(argv)
    except ValueError as e:
        if str(e) == "__help__":
            print(f"用法: python -m review_tool {USAGE}")
            return 0
        print(f"参数错误: {e}", file=sys.stderr)
        print(f"用法: python -m review_tool {USAGE}", file=sys.stderr)
        return 2
    try:
        require_enabled("clickup")
    except IntegrationDisabled as e:
        print(str(e), file=sys.stderr)
        return 2
    if not LIST_FILLIN:
        print("未配置 CLICKUP_LIST_FILLIN（见 local/.env），跳过建卡。", file=sys.stderr)
        return 2
    try:
        key, _ = load_creds()
    except CredError as e:
        print(f"凭据错误: {e}", file=sys.stderr)
        return 2
    rc, msg = run(day, apply=apply, key=key, client=client)
    print(msg)
    return rc


if __name__ == "__main__":
    raise SystemExit(main())

"""客观字段冲突合并：按来源优先级择优，被覆盖值进 history。

零 I/O：纯函数；默认 ``manual > export_file > screenshot``，可由调用方覆盖。
同来源时后写（incoming）覆盖；败者始终进入返回的 ``history``。
"""
from __future__ import annotations

from collections.abc import Sequence

from review_tool.core.records import Record, SourceKind

DEFAULT_PRIORITY: tuple[SourceKind, ...] = (
    SourceKind.MANUAL,
    SourceKind.EXPORT_FILE,
    SourceKind.SCREENSHOT,
)


def _rank(kind: SourceKind, priority: Sequence[SourceKind]) -> int:
    """越小越优先；不在列表中的来源视为最低。"""
    try:
        return list(priority).index(kind)
    except ValueError:
        return len(priority)


def merge(
    existing: Record,
    incoming: Record,
    priority: Sequence[SourceKind] | None = None,
) -> tuple[Record, tuple[Record, ...]]:
    """按 ``priority`` 合并两条观测，返回 ``(chosen, history)``。

    - 高优先级胜出；同优先级（含同来源）时 ``incoming`` 覆盖。
    - ``history`` 仅含本轮被覆盖的那条记录（败者）。
    """
    order = DEFAULT_PRIORITY if priority is None else priority
    existing_rank = _rank(existing.source_kind, order)
    incoming_rank = _rank(incoming.source_kind, order)
    if incoming_rank <= existing_rank:
        return incoming, (existing,)
    return existing, (incoming,)

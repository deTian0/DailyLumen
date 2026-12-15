"""Importer 协议：``sniff`` 识别 + ``parse`` → ``Record`` 迭代。"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, runtime_checkable

from ...core.records import Record


class UnrecognizedImport(ValueError):
    """无解析器匹配该文件。"""


@dataclass(frozen=True)
class ImportErrorInfo:
    """解析/识别失败时的结构化信息（供 failed/.error.txt 使用）。"""

    path: str
    code: str
    message: str


@runtime_checkable
class Importer(Protocol):
    """导出文件解析器。

    ``sniff`` 只看路径与文件头，不得完整读入大文件；
    ``parse`` 产出 ``Record``（``source_kind=export_file``）。
    """

    name: str

    def sniff(self, path: Path, head: bytes) -> bool:
        """是否认领该文件。"""
        ...

    def parse(self, path: Path) -> Iterable[Record]:
        """解析为 Record 序列；失败抛 ``ValueError``。"""
        ...

"""解析器注册表与自动嗅探。"""
from __future__ import annotations

from pathlib import Path

from .base import Importer, ImportErrorInfo, UnrecognizedImport

_HEAD_BYTES = 4096


class ImporterRegistry:
    """有序注册表：``sniff`` 按注册顺序选择第一个匹配者。"""

    def __init__(self) -> None:
        self._items: list[Importer] = []

    def register(self, importer: Importer) -> None:
        name = getattr(importer, "name", "") or ""
        if not str(name).strip():
            raise ValueError("Importer.name 不得为空")
        if any(i.name == importer.name for i in self._items):
            raise ValueError(f"Importer 重复注册: {importer.name}")
        self._items.append(importer)

    def clear(self) -> None:
        self._items.clear()

    def names(self) -> list[str]:
        return [i.name for i in self._items]

    def get(self, name: str) -> Importer | None:
        for i in self._items:
            if i.name == name:
                return i
        return None

    def sniff(self, path: Path | str, *, head: bytes | None = None) -> Importer:
        """自动选择解析器；无匹配抛 ``UnrecognizedImport``。"""
        p = Path(path)
        if head is None:
            head = _read_head(p)
        for imp in self._items:
            try:
                if imp.sniff(p, head):
                    return imp
            except OSError:
                continue
        raise UnrecognizedImport(
            f"无法识别导入文件: {p.name}（无匹配解析器）"
        )

    def sniff_or_error(self, path: Path | str) -> tuple[Importer | None, ImportErrorInfo | None]:
        """识别；失败时返回 ``(None, ImportErrorInfo)`` 而非抛异常。"""
        p = Path(path)
        try:
            head = _read_head(p)
        except OSError as e:
            return None, ImportErrorInfo(
                path=str(p), code="read_failed", message=f"无法读取文件头: {e}",
            )
        try:
            return self.sniff(p, head=head), None
        except UnrecognizedImport as e:
            return None, ImportErrorInfo(
                path=str(p), code="unrecognized", message=str(e),
            )


def _read_head(path: Path, n: int = _HEAD_BYTES) -> bytes:
    with path.open("rb") as f:
        return f.read(n)


_DEFAULT: ImporterRegistry | None = None


def default_registry() -> ImporterRegistry:
    """进程内默认注册表（懒创建；具体解析器由 P4.2/P4.3 注册）。"""
    global _DEFAULT
    if _DEFAULT is None:
        _DEFAULT = ImporterRegistry()
        # 延迟导入，避免循环；已实现的解析器在此登记
        try:
            from . import generic_json as _gj  # noqa: F401
        except ImportError:
            pass
        # mi_fitness 先于通用 health_connect，文件名命中时优先生效
        try:
            from . import mi_fitness_export as _mi  # noqa: F401
        except ImportError:
            pass
        try:
            from . import health_connect_csv as _hc  # noqa: F401
        except ImportError:
            pass
    return _DEFAULT


def sniff_importer(path: Path | str, *, registry: ImporterRegistry | None = None) -> Importer:
    """便捷：用默认（或给定）注册表 sniff。"""
    return (registry or default_registry()).sniff(path)

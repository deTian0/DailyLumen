"""导出文件解析器插件（I2.2）。

依赖方向：仅 ``core``；⛔ 不依赖 storage / pipeline / reports。
"""
from .base import Importer, ImportErrorInfo, UnrecognizedImport
from .registry import ImporterRegistry, default_registry, sniff_importer

__all__ = [
    "Importer",
    "ImportErrorInfo",
    "ImporterRegistry",
    "UnrecognizedImport",
    "default_registry",
    "sniff_importer",
]

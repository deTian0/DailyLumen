"""Schema 迁移子包（B2）。"""
from .registry import (
    MIGRATIONS,
    SCHEMA_VERSION_DDL,
    MigrationSpec,
    applied_versions,
    ensure_schema_version_table,
    pending_migrations,
    run_migrations,
)

__all__ = [
    "MIGRATIONS",
    "SCHEMA_VERSION_DDL",
    "MigrationSpec",
    "applied_versions",
    "ensure_schema_version_table",
    "pending_migrations",
    "run_migrations",
]

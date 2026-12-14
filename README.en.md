# DailyLumen

> A local-first personal daily review & life-steward system: turn daily structured Markdown notes into a single-source SQLite database, compute deterministic 4D scores, and run weekly/monthly/quarterly/annual analytics with an optional FastAPI + React Web dashboard.

## Highlights

- **Local-First & Privacy-Preserving**: Zero cloud lock-in. Personal logs, backups, and credentials live in gitignored `local/`.
- **Deterministic 4D Scoring**: `health` / `work` / `learn` / `life` scores calculated via reproducible anchor interpolation and threshold bands.
- **Data Reliability**: Pre-write SQLite online WAL backups (`backup` / `restore`), ordered schema migrations (`migrate --dry-run`), consistency diagnostics (`doctor --fix`), and Markdown ↔ DB drift detection.
- **Insights**: Weekly drafts (`week --draft`), consecutive missed-promise alerts, lag 0–3 correlations with sample-size gates, rolling 28-day anomaly detection, and single-file offline HTML quarter/year reviews (`review-quarter`, `review-year`).
- **Web Dashboard & PWA**: FastAPI + React/Vite UI with dark mode, WCAG AA contrast, offline read-only cache, and print/PDF export.

## Quick Start

```bash
# 1. Install dependencies (managed via uv)
uv sync --extra web

# 2. Configure local environment
cp .env.example local/.env
# Fill DAILYLUMEN_WEB_KEY (generate with: python -c "import secrets; print(secrets.token_urlsafe(32))")

# 3. Ingest Markdown reviews into SQLite
uv run python -m review_tool ingest

# 4. Run diagnostics or launch the Web dashboard
uv run python -m review_tool doctor
./start.sh   # or start.bat on Windows
```

## Architecture

Strict downward layering enforced by `tests/architecture/test_architecture.py`:

```
api → reports → pipeline → storage → core (zero I/O)
                  ↘ integrations
```

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) and `.cursor/rules/dailylumen.mdc`. All PRs must pass `ruff check .`, `mypy`, `pytest`, and `cd web && npm run lint && npm test && npm run build`.

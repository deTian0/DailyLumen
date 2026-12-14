#!/usr/bin/env bash
# DailyLumen 跨平台启动脚本（基于 uv run；Windows 请用 start.bat）
set -euo pipefail

cd "$(dirname "$0")"

PORT="8765"
if [[ $# -gt 0 && "${1:0:1}" != "-" ]]; then
  PORT="$1"
  shift
fi

if ! command -v uv >/dev/null 2>&1; then
  echo "[!] 未找到 uv 命令，请先安装：https://docs.astral.sh/uv/" >&2
  exit 1
fi

if [[ ! -f "local/.env" ]]; then
  echo "[!] 缺少 local/.env（首次运行引导）：" >&2
  echo "    1. cp .env.example local/.env" >&2
  echo "    2. 生成访问密钥并填入 DAILYLUMEN_WEB_KEY：" >&2
  echo "       python3 -c \"import secrets; print(secrets.token_urlsafe(32))\"" >&2
  exit 1
fi

if [[ ! -f "local/reviews.db" ]]; then
  echo "[!] 尚未检测到 local/reviews.db，可先运行：uv run python -m review_tool ingest" >&2
fi

echo "DailyLumen: http://127.0.0.1:${PORT}/ （Ctrl+C 退出）"
exec uv run --extra web python -m review_tool serve --port "$PORT" "$@"

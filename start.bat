@echo off
chcp 65001 >nul
rem DailyLumen Web 看板启动脚本
rem 默认只读 + 127.0.0.1；支持透传额外参数，例如：start.bat 8765 --enable-write
rem 用法：start.bat [端口] [其余 serve 参数...]（默认端口 8765）

setlocal
cd /d "%~dp0"

set PORT=8765
if not "%~1"=="" (
  set FIRST=%~1
  if not "%FIRST:~0,1%"=="-" (
    set PORT=%~1
    shift
  )
)

set EXTRA_ARGS=
:collect_args
if "%~1"=="" goto args_done
set EXTRA_ARGS=%EXTRA_ARGS% %1
shift
goto collect_args
:args_done

where uv >nul 2>nul
if errorlevel 1 (
  echo [!] 未找到 uv 命令，请先安装 uv：https://docs.astral.sh/uv/
  pause
  exit /b 1
)

if not exist "local\.env" (
  echo [!] 缺少 local\.env（首次运行引导）：
  echo     1. copy .env.example local\.env
  echo     2. 生成访问密钥并填入 DAILYLUMEN_WEB_KEY：
  echo        python -c "import secrets; print(secrets.token_urlsafe(32))"
  pause
  exit /b 1
)

if not exist "local\reviews.db" (
  echo [!] 尚未检测到 local\reviews.db，可先运行：uv run python -m review_tool ingest
)

echo DailyLumen: http://127.0.0.1:%PORT%/ （Ctrl+C 退出）
uv run --extra web python -m review_tool serve --port %PORT% %EXTRA_ARGS%
endlocal

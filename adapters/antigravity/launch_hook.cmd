:<<"::CMDLITERAL"
@echo off
setlocal
if defined BATON_PYTHON (
  "%BATON_PYTHON%" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" <nul >nul 2>&1
  if not errorlevel 1 (
    "%BATON_PYTHON%" -B -X utf8 -u "%~dp0run_hook.py" %*
    exit /b
  )
)
for %%P in (python python3) do (
  %%P -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" <nul >nul 2>&1
  if not errorlevel 1 (
    %%P -B -X utf8 -u "%~dp0run_hook.py" %*
    exit /b
  )
)
py -3 -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" <nul >nul 2>&1
if not errorlevel 1 (
  py -3 -B -X utf8 -u "%~dp0run_hook.py" %*
  exit /b
)
echo [baton-relay] Python 3.10+ not found on PATH. 1>&2
exit /b 1
::CMDLITERAL
#!/bin/sh
set -eu
SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
for cand in "${BATON_PYTHON:-}" python3 python; do
  [ -n "$cand" ] || continue
  if command -v "$cand" >/dev/null 2>&1; then
    if "$cand" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" </dev/null >/dev/null 2>&1; then
      exec "$cand" -B -X utf8 -u "$SCRIPT_DIR/run_hook.py" "$@"
    fi
  fi
done
echo "[baton-relay] Python 3.10+ not found on PATH." >&2
exit 1

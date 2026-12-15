@echo off
setlocal
pushd "%~dp0"
if errorlevel 1 (
    echo Could not open the spike-pipe-to-lsl directory.
    pause
    exit /b 1
)

where uv.exe >nul 2>&1
if errorlevel 1 (
    echo uv.exe was not found on PATH. Install uv and try again.
    popd
    pause
    exit /b 1
)

uv.exe run --locked spike-pipe-to-lsl gui %*
set "viewer_exit_code=%ERRORLEVEL%"
popd
if not "%viewer_exit_code%"=="0" (
    echo The viewer exited with code %viewer_exit_code%.
    pause
)
exit /b %viewer_exit_code%

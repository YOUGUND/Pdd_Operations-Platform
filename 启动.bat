@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "EC_PORT=8080"
echo.
echo   正在启动 电商运营中台 ...
echo   若 %EC_PORT% 被占用会自动结束旧进程；关闭本窗口即停止服务。
echo.

REM 启动前先清端口（python 里还会再清一次）
for /f "tokens=5" %%P in ('netstat -ano -p tcp ^| findstr /R /C:":%EC_PORT% .*LISTENING"') do (
  if not "%%P"=="0" (
    echo   [清理] 结束占用 %EC_PORT% 的进程 PID %%P
    taskkill /F /PID %%P >nul 2>&1
  )
)

start "" "http://127.0.0.1:%EC_PORT%"
python -m app.server
echo.
pause

@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo.
echo   正在启动 电商运营中台 ...
echo   启动后浏览器会自动打开，关闭本窗口即停止服务。
echo.
start "" http://127.0.0.1:8080
python -m app.server
pause

@echo off
chcp 65001 >nul
cd /d "%~dp0"
python -m pip install --upgrade pyinstaller
if errorlevel 1 goto failed
python -m PyInstaller --noconfirm --clean --windowed --onedir --name "A股悬浮盯盘" "A股悬浮盯盘.py"
if errorlevel 1 goto failed
echo.
echo 构建成功：dist\A股悬浮盯盘\A股悬浮盯盘.exe
pause
exit /b 0
:failed
echo 构建失败，请检查 Python 和网络环境。
pause
exit /b 1

@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "PATH=C:\Users\sunri\.local\mingit\cmd;C:\Users\sunri\.local\bin;%PATH%"

echo ========================================
echo GEMINI KEIBA LAB - GitHub Pages 公開更新
echo ========================================
git status -s
git add web/ data/keiba_data.json data/qualitative_notes.json data/predictions/ data/results/
git diff --cached --quiet
if %errorlevel% equ 0 (
  echo 更新されたデータはありません。
  pause
  exit /b 0
)

for /f %%i in ('powershell -NoProfile -Command "Get-Date -Format yyyy-MM-dd_HHmm"') do set "TS=%%i"
git commit -m "Update keiba data (%TS%)"
git push origin main

echo.
echo 公開リクエストを送信しました！1〜2分でスマホサイトに反映されます：
echo https://sunrise-yama.github.io/gemini-keiba-lab/
pause

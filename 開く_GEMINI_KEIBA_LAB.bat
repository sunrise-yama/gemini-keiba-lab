@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo GEMINI KEIBA LAB を起動しています...
echo ブラウザで http://127.0.0.1:8765/ を開きます。
echo （終了するときはこの黒い画面を閉じてください）
start "" "http://127.0.0.1:8765/"
C:\Users\sunri\.local\bin\uv.exe run python -m http.server 8765 --bind 127.0.0.1 --directory web
pause

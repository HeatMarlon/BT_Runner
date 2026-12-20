@echo off
chcp 65001 >nul
cd /d "%~dp0"
rem v2.10: パック作成の窓だけを開く（ランナーの「パック作成…」ボタンと同じ窓）
set "PY="
where py >nul 2>&1 && set "PY=py -3"
if not defined PY (
  where python >nul 2>&1 && set "PY=python"
)
if not defined PY (
  echo Python が見つかりません。python.org の Windows 版を入れて、PATH に入れてください。
  pause
  exit /b 1
)
%PY% "%~dp0pack_builder.py"
if errorlevel 1 (
  echo 起動に失敗しました。起動.bat で一度ランナーを開いてみてください。
  pause
)

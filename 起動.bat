@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "LOG=%~dp0launch_error.txt"

echo. > "%LOG%"
echo BT_Runner launch >> "%LOG%"
echo %DATE% %TIME% >> "%LOG%"

set "PY="
where py >nul 2>&1 && set "PY=py -3"
if not defined PY (
  where python >nul 2>&1 && set "PY=python"
)
if not defined PY (
  echo Python が見つからない。python.org の Windows版を入れて PATH に入れて。
  echo Python not found.>> "%LOG%"
  pause
  exit /b 1
)

echo using %PY% >> "%LOG%"
%PY% -c "import tkinter" >> "%LOG%" 2>&1
if errorlevel 1 (
  echo tkinter が無い。Store版Pythonはやめて、python.org のインストーラを使って。
  echo 詳細は launch_error.txt
  pause
  exit /b 1
)

%PY% "%~dp0BT_App.py"
if errorlevel 1 (
  echo 起動に失敗した。launch_error.txt を見て。
  pause
)

@echo off
chcp 65001 >nul
cd /d "%~dp0"
rem v2.10: 画面なしの連続実行。すぐ回し始めるので、最初に確認する（-Yes / -ConvertOnly を付けたときは聞かない）
if /i "%~1"=="-Yes" goto go
if /i "%~1"=="-ConvertOnly" goto go
echo run.bat は、画面を出さずに jobs.csv の ON のジョブを全部、すぐに回し始めます。
echo 画面で使うときは 起動.bat を開いてください。
echo.
set "ANS="
set /p ANS=続けますか？ (Y/N): 
if /i not "%ANS%"=="Y" (
  echo やめました。
  pause
  exit /b 0
)
:go
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0run.ps1" %*
echo.
pause

@echo off
rem %1 = NIFTY or SENSEX. Retries until the script prints ALL DONE (max 30 tries, 5 min apart).
cd /d C:\trading\fyers_data_pipeline
set LOG=logs\breeze_1s_%1.log
for /L %%i in (1,1,30) do (
  .venv\Scripts\python.exe -m options.breeze.download_1s_tofro --index %1 --start 2026-09-01 --end 2026-12-01 >> %LOG% 2>&1
  findstr /c:"ALL DONE" %LOG% >nul && goto :eof
  echo %date% %time% run ended without ALL DONE, retry %%i in 5 min >> %LOG%
  timeout /t 300 /nobreak >nul
)

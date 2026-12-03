@echo off
rem Breeze 1-second HISTORY job (owner 3-Dec-2026): NIFTY 0/1 DTE + Fridays, SENSEX 0/1 DTE, split over two ICICI accounts.
rem   %1 job name   %2 NIFTY|SENSEX   %3 start   %4 end   %5 account (1 | 2)
rem Account 2 waits until BREEZE2_* keys are in deployment\.env. SENSEX jobs wait for the SENSEX expiry calendar
rem (account 1 builds it once: BSE moved the weekly Friday -> Tuesday -> Thursday).
rem Retries until the script prints ALL DONE (resumes: finished days / contracts are skipped).
cd /d C:\trading\fyers_data_pipeline
set LOG=logs\breeze_1s_%1.log
set BREEZE_ACCOUNT=%5
set CAL=data\BREEZE_OPTIONS\BSESEN\sensex_expiry_calendar.csv

:creds
if "%5"=="1" goto cal
findstr /b /c:"BREEZE%5_API_KEY=" deployment\.env >nul && goto cal
echo %date% %time% waiting for BREEZE%5_API_KEY etc. in deployment\.env >> %LOG%
timeout /t 600 /nobreak >nul
goto creds

:cal
if not "%2"=="SENSEX" goto run
if exist %CAL%.done goto run
if not "%5"=="1" goto calwait
echo %date% %time% building SENSEX expiry calendar >> %LOG%
.venv\Scripts\python.exe -m options.breeze.sensex_calendar --start 2023-05-01 --end 2026-09-03 >> logs\breeze_sensex_calendar.log 2>&1
if not exist %CAL% (
  echo %date% %time% calendar failed, retry in 5 min >> %LOG%
  timeout /t 300 /nobreak >nul
  goto cal
)
echo done > %CAL%.done
goto run
:calwait
echo %date% %time% waiting for the SENSEX expiry calendar >> %LOG%
timeout /t 600 /nobreak >nul
goto cal

:run
for /L %%i in (1,1,500) do (
  .venv\Scripts\python.exe -m options.breeze.download_1s_tofro --index %2 --start %3 --end %4 >> %LOG% 2>&1
  findstr /c:"ALL DONE" %LOG% >nul && goto :eof
  echo %date% %time% run ended without ALL DONE, retry %%i in 5 min >> %LOG%
  timeout /t 300 /nobreak >nul
)

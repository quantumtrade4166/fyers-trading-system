@echo off
REM -- Charts Terminal launcher (read-only charts; never places orders) -----------------------------
REM Run by the scheduled task "ChartsTerminal": at boot and every 5 minutes (a running server makes the
REM extra start a no-op: the task ignores new instances and port 47710 admits one server only).
REM Daily changes (Kite token, instrument list, tick budget) are picked up in-process: no daily restart.
REM CRASH RESTART: any exit = restarted here; quick repeated crashes back off 10 s, 30 s, 60 s, 5 min.
REM A run of 5+ min resets the back-off.
REM Served on 127.0.0.1:47710 -> Cloudflare tunnel -> https://charts.trading.contact (Access + own lock).

setlocal EnableDelayedExpansion
cd /d C:\trading\fyers_data_pipeline
if not exist logs mkdir logs
set LOG=logs\charts_terminal_stdout.log
set FAILS=0

:run
call :now T0
.venv\Scripts\python.exe -u -m charts_terminal.server >> %LOG% 2>&1
set RC=!ERRORLEVEL!
call :now T1
set /a RAN=T1-T0
if !RAN! GEQ 300 set FAILS=0
set /a FAILS+=1
set WAIT=10
if !FAILS! GEQ 2 set WAIT=30
if !FAILS! GEQ 3 set WAIT=60
if !FAILS! GEQ 5 set WAIT=300
echo [%date% %time%] launcher: SERVER STOPPED code !RC! after !RAN! s - restart !FAILS! in !WAIT! s >> %LOG%
set /a PINGS=WAIT+1
ping -n !PINGS! 127.0.0.1 >nul
goto run

:now
for /f %%t in ('powershell -NoProfile -Command "[DateTimeOffset]::Now.ToUnixTimeSeconds()"') do set %1=%%t
exit /b 0

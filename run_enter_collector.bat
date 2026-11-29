@echo off
rem ---------------------------------------------------------------------------
rem  Keeps enter_collector.py running. If the bot stops or crashes, this waits a
rem  few seconds and starts it again, and writes each stop to watchdog.log.
rem
rem  Put this file in the same folder as enter_collector.py and settings.ini.
rem  Double-click it, or start it from Windows Task Scheduler (see the README).
rem  To stop everything: close this window (or press Ctrl+C and answer Y).
rem  Run only ONE copy at a time, or the bot will answer twice in chat.
rem ---------------------------------------------------------------------------
title CRU enter_collector watchdog
cd /d "%~dp0"

rem If "python" doesn't work on your PC, change this to: py
set PYTHON=py
rem Seconds to wait before restarting
set WAIT_SECONDS=10

:loop
echo [%date% %time%] Starting enter_collector.py
%PYTHON% enter_collector.py
set EXITCODE=%errorlevel%
echo [%date% %time%] enter_collector.py stopped (exit code %EXITCODE%) >> watchdog.log

rem Exit code 2 = a problem in settings.ini. Restarting can't fix that, so stop and show the message.
if %EXITCODE%==2 (
    echo.
    echo The bot can't start because of a settings problem. Read the message above.
    echo Fix settings.ini, then run this file again.
    pause
    exit /b 2
)

echo.
echo The bot stopped. Restarting in %WAIT_SECONDS% seconds. Close this window to stop.
rem ping is used as the delay because it also works when Windows runs this with no window
set /a PINGS=%WAIT_SECONDS%+1
ping -n %PINGS% 127.0.0.1 >nul
goto loop

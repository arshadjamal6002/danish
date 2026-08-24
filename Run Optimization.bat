@echo off
title Building Energy Optimizer
cd /d "%~dp0"

if not defined ENERGYPLUS_HOME set "ENERGYPLUS_HOME=F:\"

echo.
echo  Starting Building Energy Optimizer...
echo  (Leave this window open while it runs.)
echo.

python run.py
if errorlevel 1 (
  echo.
  echo  The run did not finish successfully.
  echo  Check results\run_log.txt for details.
  pause
)

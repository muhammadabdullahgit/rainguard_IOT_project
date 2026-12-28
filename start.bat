@echo off
rem Starts the whole system and opens the console and the dashboard.
cd /d "%~dp0"
title RainGuard
docker info >nul 2>&1
if errorlevel 1 (
  echo Docker is not running.
  echo Open Docker Desktop, wait until it says it is running, then start this file again.
  pause
  exit /b 1
)
echo Starting RainGuard. The first start downloads about 1-2 GB and can take 10 to 20 minutes.
docker compose up -d --build
if errorlevel 1 (
  echo.
  echo Something failed. Read the last lines above, or see "Troubleshooting" in README.md.
  pause
  exit /b 1
)
echo Waiting for the console...
for /l %%i in (1,1,60) do (
  curl -s -f -o nul http://localhost:8080/api/health && goto ready
  ping -n 3 127.0.0.1 >nul
)
echo The console did not answer. Run: docker compose logs console
pause
exit /b 1
:ready
start "" http://localhost:8080
start "" http://localhost:3000
echo.
echo RainGuard is running.
echo   Console  http://localhost:8080
echo   Grafana  http://localhost:3000
echo Use stop.bat to stop it.
pause

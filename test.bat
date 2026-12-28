@echo off
rem Runs all automated tests against the running system.
cd /d "%~dp0"
docker compose up -d --build
docker compose run --rm tests
echo.
echo Expected result: 67 passed
pause

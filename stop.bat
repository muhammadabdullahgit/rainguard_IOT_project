@echo off
rem Stops all containers. Stored data is kept.
cd /d "%~dp0"
docker compose down
pause

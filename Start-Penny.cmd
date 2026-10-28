@echo off
cd /d "%~dp0"
docker compose up --build -d
if errorlevel 1 (
  echo Could not start Penny. Make sure Docker Desktop is running.
  pause
  exit /b 1
)
start "" "http://127.0.0.1:8080"
echo Penny is running at http://127.0.0.1:8080
pause

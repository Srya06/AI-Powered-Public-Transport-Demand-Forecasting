@echo off
title NATIPS - Public Transport Demand Forecasting
echo =======================================================
echo  Starting NATIPS v2.0 AI Command Center Local Server...
echo =======================================================
echo.
echo Dashboard will be available at: http://127.0.0.1:8000
echo Press Ctrl+C in this terminal window to stop the server.
echo.
timeout /t 2 >nul
start http://127.0.0.1:8000
python fastapi_app.py
pause


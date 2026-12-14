Write-Host "=======================================================" -ForegroundColor Cyan
Write-Host " Starting NATIPS v2.0 AI Command Center Local Server..." -ForegroundColor Green
Write-Host "=======================================================" -ForegroundColor Cyan
Write-Host "Dashboard will open at: http://127.0.0.1:8000" -ForegroundColor Yellow
Write-Host "Press Ctrl+C to stop the server.`n" -ForegroundColor Gray

Start-Sleep -Seconds 1
Start-Process "http://127.0.0.1:8000"
python fastapi_app.py


#!/bin/powershell
# Quick wallet connection checker
# Run: .\check_wallet.ps1

Write-Host "Activating virtual environment..." -ForegroundColor Cyan
& ".\.venv\Scripts\Activate.ps1"

Write-Host "Checking wallet connection and balance..." -ForegroundColor Green
python scripts/check_wallet.py

if ($LASTEXITCODE -eq 0) {
    Write-Host "`n✓ Wallet check passed!" -ForegroundColor Green
} else {
    Write-Host "`n⚠ Wallet check failed. Please verify your .env configuration." -ForegroundColor Yellow
}

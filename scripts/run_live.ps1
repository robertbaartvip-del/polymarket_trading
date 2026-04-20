$ErrorActionPreference = "Stop"

# Safety: require explicit confirmation to enable live trading.
if ($env:POLY_LIVE_CONFIRM -ne "YES") {
  Write-Host "Refusing to start live trading without POLY_LIVE_CONFIRM=YES" -ForegroundColor Red
  Write-Host "Example:" -ForegroundColor Yellow
  Write-Host '  $env:POLY_LIVE_CONFIRM="YES"' -ForegroundColor Yellow
  Write-Host '  .\scripts\run_live.ps1' -ForegroundColor Yellow
  exit 2
}

$env:POLY_TRADING_MODE = "live"
$env:PYTHONPATH = "src"

python -m polymarket_bot.main

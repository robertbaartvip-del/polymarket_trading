# Live Mode Deployment Checklist

## ⚠️ CRITICAL: Before You Start

**You are about to trade with real money.** This requires extreme discipline, careful testing, and risk management. Follow every step in this guide.

---

## Phase 1: Pre-Deployment Validation (MANDATORY)

### A. Paper Trading Success Criteria ✅

**Must complete 5-7 days of profitable paper trading FIRST:**

```bash
# Check your paper trading results
python scripts/backtest_momentum.py --db logs/momentum_trades.db --pretty
```

Success looks like:

- [ ] `total_entries` ≥ 50 trades minimum
- [ ] `success_rate_85_to_95_before_forced_exit` ≥ 60%
- [ ] `win_rate` ≥ 55%
- [ ] `total_pnl_usd` is POSITIVE (not break-even)
- [ ] `max_drawdown_usd` ≤ 15% of `MAX_POSITION_USD`
- [ ] No crashes or import errors in logs

If any metric fails: **DO NOT GO LIVE.** Tune parameters and re-test.

### B. Code Review ✅

- [ ] Read [MOMENTUM_STRATEGY.md](MOMENTUM_STRATEGY.md) completely
- [ ] Understand entry rule: best ask ≤ 0.85
- [ ] Understand exit rules: target ≥ 0.95, stop ≤ 0.78, forced at ≤30s
- [ ] Understand cooldowns: 20s normal, 45s after loss
- [ ] Review [src/polymarket_bot/momentum_controller.py](src/polymarket_bot/momentum_controller.py) orchestration
- [ ] Verify stop loss is HARD STOP (no exceptions)

### C. Test Environment ✅

```bash
# Verify clean state
rm logs/momentum_trades.db 2>/dev/null

# Run 5 min test: bot should start, connect, discover markets
$env:POLY_TRADING_MODE = "paper"
$env:POLY_BOT_INTERVAL_SEC = "5"
python -m polymarket_bot.main
# Watch logs for 5 minutes, then Ctrl+C
# Should see: market discovery, orderbook fetches, strategy initialized
```

- [ ] No connection errors
- [ ] No import failures
- [ ] Market discovery works
- [ ] Orderbook data flowing

### D. Database Backup ✅

```bash
# Backup paper trading database
copy logs/momentum_trades.db logs/momentum_trades_paper_backup.db
```

- [ ] Backup created and verified ✓

---

## Phase 2: Funding & Security Setup

### A. Create funded Polymarket account ✅

- [ ] Have Polymarket account created
- [ ] Have USDC balance ready (start with $50-100 minimum)
- [ ] Test wallet connection: `python -c "from polymarket_bot.clients import *; print('✓')"`

### B. API Keys & Private Key ✅

**NEVER commit these to git. NEVER share them.**

```bash
# Generate fresh private key (or use existing)
# In .env, set ONLY these (no other keys):
POLY_PRIVATE_KEY="0x..."        # Your private key
POLY_FUNDER="0x..."             # Your wallet address
POLY_API_KEY="..."              # If using REST (optional)
```

Security checklist:

- [ ] Key NOT in git (check `.gitignore` includes `.env`)
- [ ] Key NOT in chat / Slack / email
- [ ] Key is hex string starting with `0x`
- [ ] Funder is valid Ethereum address
- [ ] Test connection with paper mode first (below)

### C. Verify Credentials (Paper Mode) ✅

```powershell
# Edit .env:
# - Keep POLY_TRADING_MODE = "paper"
# - Set POLY_PRIVATE_KEY and POLY_FUNDER
# - Keep STRATEGY_ENABLED = "true"
# - Keep MAX_POSITION_USD = "5"

# Start bot in paper mode WITH credentials
python -m polymarket_bot.main

# Watch logs for error messages
# Should say: "Paper mode: credentials validated" or similar
# If auth error: check key format and permissions
```

- [ ] Credentials accepted
- [ ] No auth errors in logs
- [ ] Bot runs cleanly for 5+ minutes

---

## Phase 3: Strict Risk Parameters

### A. Position Sizing (Start Tiny) ✅

```env
# Edit .env with EXTREME CONSERVATISM:
MAX_POSITION_USD=5.00          # NOT $25, NOT $10 — literally $5 first
ENTRY_THRESHOLD=0.85           # SAME as paper mode
TARGET_EXIT_THRESHOLD=0.95     # SAME as paper mode
STOP_LOSS_THRESHOLD=0.78       # SAME as paper mode — HARD REQUIREMENT
```

Position sizing progression:

- **Week 1**: $5 per trade (tiny, lots of data)
- **Week 2**: $10 per trade (if week 1 profitable)
- **Week 3**: $15 per trade (if weeks 1+2 profitable)
- **Week 4+**: $25 per trade (only if consistent success + drawdown okay)

**Rule**: Never increase position size after a loss week. Wait until next profitable week.

### B. Daily/Weekly Loss Limits ✅

```env
# Add to .env (or enforce manually):
DAILY_LOSS_LIMIT_USD=50        # Stop if down $50 in a day
WEEKLY_LOSS_LIMIT_USD=100      # Stop if down $100 in a week
```

Manual enforcement:

- [ ] Check `logs/momentum_trades.db` daily for cumulative PnL
- [ ] If `total_pnl_usd` < -$50: **PAUSE BOT IMMEDIATELY**
- [ ] Review what went wrong
- [ ] Only restart after fix validated in paper mode

### C. Time Limits ✅

```env
# Only run during hours when you can monitor:
# - Avoid overnight / unattended trading
# - Avoid weekends if market less liquid
# - Suggested: 9am-5pm your timezone only
```

- [ ] Will only run bot during monitored hours
- [ ] Have alerts set up for large losses

---

## Phase 4: Kill Switches & Emergency Procedures

### A. Emergency Stop (Know It Cold) ✅

**If anything goes wrong, do THIS immediately:**

```powershell
# 1. Kill the process
Ctrl+C in terminal running python -m polymarket_bot.main

# 2. Check open positions
curl http://localhost:8000/api/v1/strategy/trades?limit=5

# 3. If position is stuck (should have exited but didn't):
#    Edit .env: FORCED_EXIT_SECONDS=0
#    Restart bot (will force-exit any open position on first loop)

# 4. Stop the dashboard
Ctrl+C in uvicorn terminal

# 5. Review logs
cat logs/momentum_trades.db | sqlite3 "SELECT * FROM momentum_trades ORDER BY created_at DESC LIMIT 5"
```

- [ ] Know this procedure cold
- [ ] Can execute it in < 30 seconds
- [ ] Have it written on a sticky note if needed

### B. Circuit Breakers ✅

If ANY of these happen, stop immediately and debug:

```
1. Entry without corresponding exit in logs → STOP
2. Position size larger than MAX_POSITION_USD → STOP
3. Exit price outside [0.78, 0.95] for non-forced exits → STOP
4. More than 5 consecutive losses → STOP & REVIEW
5. Daily PnL < -$50 → STOP
6. Orderbook stale (> 2500ms) for > 10 minutes → STOP
7. Bot crashes or hangs → STOP & RESTART
8. Database locked error → STOP & INVESTIGATE
```

- [ ] Understand all circuit breakers
- [ ] Know what each one means
- [ ] Have debugging plan for each

### C. Rollback Plan ✅

If strategy breaks:

```bash
# Revert to last stable paper mode
copy logs/momentum_trades_paper_backup.db logs/momentum_trades.db

# Stop live mode
# Edit .env: POLY_TRADING_MODE=paper

# Restart in paper mode, investigate
python -m polymarket_bot.main

# After fix validated, retry live
```

- [ ] Backup exists: [logs/momentum_trades_paper_backup.db](logs/momentum_trades_paper_backup.db)
- [ ] Know how to restore it
- [ ] Have documented the rollback steps

---

## Phase 5: Pre-Launch Checklist

### A. Configuration Review ✅

Run this script to validate .env:

```bash
python -c "
from polymarket_bot.config import load_settings
try:
    s = load_settings()
    print(f'✓ Entry: {s.momentum_strategy.entry_threshold}')
    print(f'✓ Target: {s.momentum_strategy.target_exit_threshold}')
    print(f'✓ Stop: {s.momentum_strategy.stop_loss_threshold}')
    print(f'✓ Max size: ${s.momentum_strategy.max_position_usd}')
    print(f'✓ Mode: {s.execution.mode}')
    print(f'✓ Strategy enabled: {s.momentum_strategy.enabled}')
    print('✓ All config OK - safe to launch')
except Exception as e:
    print(f'✗ ERROR: {e}')
"
```

Expected output:

```
✓ Entry: 0.85
✓ Target: 0.95
✓ Stop: 0.78
✓ Max size: $5.0
✓ Mode: live
✓ Strategy enabled: True
✓ All config OK - safe to launch
```

- [ ] All values match your intended settings
- [ ] Max size is intentionally small ($5-10)
- [ ] Mode is "live" (if you verified paper mode works)
- [ ] Strategy enabled

### B. Database Integrity ✅

```bash
# Verify database is clean and works
python -c "
from polymarket_bot.momentum_repository import MomentumTradeRepository
repo = MomentumTradeRepository('logs/momentum_trades.db')
perf = repo.get_performance_summary()
print(f'Paper trades on file: {perf[\"total_trades\"]}')
print(f'Paper win rate: {perf[\"win_rate\"]:.1%}')
print('Database OK')
"
```

- [ ] Database opens without error
- [ ] Can query trades
- [ ] Performance summary loads

### C. Network Test ✅

```bash
# Test Polymarket API connectivity
python -c "
import asyncio
from py_clob_client.client import ClobClient

async def test():
    client = ClobClient(
        'https://clob.polymarket.com',
        key='test',
        funder='0x...'
    )
    # Try health check
    await client.get_server_time()
    print('✓ Polymarket API reachable')

asyncio.run(test())
"
```

- [ ] Can reach Polymarket API
- [ ] No network errors

### D. Final Safety Check ✅

- [ ] Understood all exit conditions (target, stop, forced, cooldown)
- [ ] Killed real credentials from chat/email
- [ ] Have emergency stop procedure memorized
- [ ] Have loss limits set up
- [ ] Have monitoring alerts enabled
- [ ] Paper trading results validated (>60% success rate)
- [ ] Informed someone you're going live (buddy system)

---

## Phase 6: Launch (First Time Only)

### A. Start Dashboard First ✅

```powershell
# Terminal 1: Start web server
$env:PYTHONPATH = "src"
uvicorn polymarket_bot.web.app:app --port 8000

# Open browser to http://localhost:8000
# Verify:
# - Momentum card loads ✓
# - "Success rate" section visible ✓
# - API health OK ✓
```

- [ ] Dashboard loads and responsive
- [ ] Can see API endpoints working

### B. Start Bot in Live Mode ✅

```powershell
# Terminal 2: Start bot (with live credentials)
$env:PYTHONPATH = "src"
$env:POLY_TRADING_MODE = "live"
$env:MAX_POSITION_USD = "5"
python -m polymarket_bot.main

# Watch logs carefully for first 30 seconds
# Should see:
# - Settings loaded
# - Credentials verified (no auth errors)
# - Market discovery starting
# - Orderbook fetches
# - No crashes
```

- [ ] Bot starts cleanly
- [ ] No import errors
- [ ] Credentials accepted
- [ ] Market discovery works
- [ ] First orderbook fetches appear in logs

### C. Monitor First 15 Minutes ✅

**Do NOT leave bot unattended for first 15 minutes.**

Watch for:

- [ ] Market discovery finds BTC markets
- [ ] Orderbook data flowing (fresh updates)
- [ ] Strategy evaluates signals correctly
- [ ] Dashboard updates (should show potential trades)
- [ ] NO errors in terminal
- [ ] NO crashes

**If anything looks wrong:** Hit Ctrl+C immediately, check logs, fix, and restart.

### D. First Trade Entry (If It Happens) ✅

If bot enters a trade, watch closely:

- [ ] Position appears in logs: "Entered [YES/NO] at $X.XX"
- [ ] Position shows in dashboard
- [ ] Exit logic evaluates correctly
- [ ] Exit happens within expected time (target/stop/forced)
- [ ] Position marked as closed in DB

---

## Phase 7: First Week Monitoring Protocol

### Daily (Every Day, Non-Negotiable)

```bash
# Every morning before work
python scripts/backtest_momentum.py --db logs/momentum_trades.db --pretty | grep -E "total_pnl|win_rate|total_trades"
```

Check:

- [ ] Total PnL is positive (or only small losses)
- [ ] Win rate ≥ 55% (same as paper mode)
- [ ] No unexpected death/crashes overnight
- [ ] New trades present (strategy is active)

If PnL < -$50: **STOP BOT IMMEDIATELY. DEBUG BEFORE RESTARTING.**

### 4x Daily (Check During Work Hours)

```bash
# 10am, 1pm, 4pm: Quick dashboard check
curl http://localhost:8000/api/v1/strategy/performance | jq "."
```

Should show growth or stability, not decline.

### Weekly Summary

```bash
# Every Friday or Sunday
python scripts/backtest_momentum.py --db logs/momentum_trades.db --pretty
```

Print this out and review:

1. Is `success_rate_85_to_95_before_forced_exit` ≥ 60%?
2. Is `win_rate` ≥ 55%?
3. Is `total_pnl_usd` positive?
4. Any patterns in losses?

**Only increase position size if ALL three checks pass.**

---

## Phase 8: Position Sizing Progression

### Week 1: $5 per trade ($25 max risk per week)

```env
MAX_POSITION_USD=5
```

Success criteria:

- [ ] 20+ trades completed
- [ ] Win rate ≥ 55%
- [ ] PnL positive
- [ ] No crashes/errors
- [ ] Stop loss triggered at least once (verify it works!)

If successful → **Week 2 increase approved.**

### Week 2: Move to $10 per trade ($50 max risk per week)

```env
MAX_POSITION_USD=10
```

Success criteria (same as Week 1):

- [ ] 20+ trades completed
- [ ] Win rate ≥ 55% (or better than paper)
- [ ] PnL positive (cumulative Week 1 + Week 2)
- [ ] No unexpected behavior
- [ ] Stop loss works on real money (verify once)

If successful → **Week 3 increase approved.**

### Week 3: Move to $15 per trade ($75 max risk per week)

```env
MAX_POSITION_USD=15
```

Success criteria:

- [ ] 20+ trades completed
- [ ] Drawdown < $30 (max)
- [ ] Win rate stable or improving
- [ ] No consecutive loss streaks > 3

If successful → **Week 4 increase approved.**

### Week 4+: Move to $25 per trade (production size)

```env
MAX_POSITION_USD=25
```

**Only do this if:**

- [ ] 4+ weeks of consistent profitability
- [ ] Win rate steady ≥ 55%
- [ ] Cumulative PnL well into positive territory (+$500+)
- [ ] Max drawdown never exceeded $50
- [ ] You fully trust the bot

---

## Phase 9: Ongoing Monitoring (Weeks 2+)

### Performance Benchmarks to Watch

| Metric                | Target | Alert If                    |
| --------------------- | ------ | --------------------------- |
| Win rate              | 55-75% | < 50%                       |
| Avg trades/day        | 10-20  | < 5 (maybe market illiquid) |
| Avg PnL/trade         | $5-15  | Negative                    |
| Daily max loss        | < $25  | > $50                       |
| Consecutive losses    | < 3    | > 5 in a row                |
| Strategy success rate | 60%+   | < 55%                       |

### Weekly Decision Tree

```
Is cumulative PnL positive?
├─ YES: Is win rate ≥ 55%?
│       ├─ YES: Continue as-is, consider size increase next week
│       └─ NO: Check latest 20 trades, investigate issues, pause if unclear
└─ NO: Stop bot immediately, review week, debug before resuming
```

### Monthly Review (End of Each Month)

```bash
# Generate full backtest
python scripts/backtest_momentum.py --db logs/momentum_trades.db --pretty > backtest_$(date +%Y%m%d).json

# Compare to previous month
# Questions to answer:
# 1. Is success rate stable or improving?
# 2. Is PnL compounding?
# 3. Are we making on profitable months and losing on down months?
# 4. Should we scale position size?
# 5. Should we adjust entry/target/stop thresholds?
```

---

## Phase 10: Troubleshooting Guide

### "No trades executing"

```bash
# Check 1: Is strategy enabled?
grep STRATEGY_ENABLED .env
# Must be: STRATEGY_ENABLED=true

# Check 2: Are markets available?
curl "https://clob.polymarket.com/markets" | jq ".markets | length"
# Should return > 0

# Check 3: Do any markets match entry criteria?
python scripts/backtest_momentum.py --db logs/momentum_trades.db
# Check output for blocked reasons (spread too wide? no depth?)

# Check 4: Recent logs
tail -50 <your_bot_log_file>
# Look for "Entry blocked:" messages
```

### "Position stuck / won't exit"

```bash
# Emergency exit: Set forced exit to 0 seconds
$env:FORCED_EXIT_SECONDS = "0"
# Restart bot

# Bot will force-exit position on first iteration
# Then review what went wrong
```

### "Losing money (win rate < 50%)"

**STOP immediately.** Do NOT continue trading.

```bash
# Review last 50 trades
python scripts/backtest_momentum.py --db logs/momentum_trades.db --pretty | head -100

# Check for patterns:
# - Are stops being hit? (bad entry threshold?)
# - Are targets never hit? (target too high?)
# - Are forced exits common? (time to expiry too short?)

# Fix in paper mode first:
# 1. Revert to POLY_TRADING_MODE=paper
# 2. Adjust one parameter at a time
# 3. Test for 50+ trades
# 4. Only resume live if fixed

# Example: If stops being hit too often
# Adjust: ENTRY_THRESHOLD=0.87 (higher = less aggressive) or STOP_LOSS_THRESHOLD=0.75 (higher = more room)
```

### "Database locked"

```bash
# Check for stray processes
Get-Process python | Where-Object {$_.ProcessName -like "*python*"}

# Kill any extra Python processes
Get-Process python | Stop-Process -Force

# Restart bot
python -m polymarket_bot.main
```

### "Credentials rejected"

```bash
# Check key format
$key = $env:POLY_PRIVATE_KEY
if ($key.StartsWith("0x")) {
    Write-Host "✓ Key has 0x prefix"
} else {
    Write-Host "✗ Key missing 0x prefix"
}

# Validate it's hex
if ($key -match '^0x[0-9a-fA-F]+$') {
    Write-Host "✓ Key is valid hexadecimal"
} else {
    Write-Host "✗ Key contains invalid characters"
}

# Check length (should be 66 chars: 0x + 64 hex digits)
Write-Host "Key length: $($key.Length) (should be 66)"
```

---

## Critical Reminders

🔴 **STOP if:**

- Win rate drops below 50%
- Daily loss exceeds $50
- Bot crashes reproducibly
- Orderbook data stale for > 10 min
- Stop loss doesn't trigger when it should
- Position doesn't close automatically

🟡 **INVESTIGATE if:**

- Any trade exits without hitting target or stop
- Trade size differs from MAX_POSITION_USD
- New trades not appearing in dashboard
- Success rate drops below 60%

🟢 **PROCEED if:**

- Metrics match paper trading performance
- Stop loss works reliably
- Profits consistent
- No errors or warnings

---

## Contact Points

- **Bot crashes?** Check logs/ directory, save error message, rollback to paper mode
- **Exchange down?** Bot will retry forever; manually stop if market truly down
- **Lost money?** Review backtest, identify root cause, don't restart until fixed
- **Uncertain?** Pause bot, move to paper mode, validate hypothesis, resume

---

## Final Checklist Before Clicking "Run"

- [ ] Completed 5+ days successful paper trading
- [ ] Success rate in paper ≥ 60%
- [ ] Total PnL in paper is positive
- [ ] Have USDC funded account on Polymarket
- [ ] Private key stored securely, NOT in git
- [ ] Know emergency stop procedure cold
- [ ] Have daily/weekly loss limits set
- [ ] Dashboard tested and working
- [ ] Database integrity verified
- [ ] First trade manually validated in test
- [ ] Position sizing intentionally small ($5 start)
- [ ] Can monitor during first 15 minutes
- [ ] Have backup of paper trading results
- [ ] Told someone I'm going live (accountability)
- [ ] Ready to stop immediately if anything looks wrong

**If ANY of these unchecked → DO NOT PROCEED YET.**

---

## You're Live! 🚀

Success looks like:

- Profitable days
- Win rate 55-70%
- Trades executing within expected prices
- Stops working reliably
- Dashboard showing real P&L growth

Keep winning 📈

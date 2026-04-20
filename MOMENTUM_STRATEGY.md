# Momentum Strategy Implementation Summary

## Overview

A production-grade momentum/continuation strategy has been added to the Polymarket BTC 5-minute trading bot. The strategy enters on executable prices ≤0.85 and targets ≥0.95 exit.

**Key Principle**: All triggers use **executable orderbook prices** (best ask for entry, best bid for exit), not midpoints or model prices.

---

## Changed & New Files

### Configuration

- **[src/polymarket_bot/config.py](src/polymarket_bot/config.py)**
  - Added `MomentumStrategySettings` dataclass with 17 strategy parameters
  - Added `momentum_strategy` field to `BotSettings`
  - Load all momentum vars from `.env.example`

- **[.env.example](.env.example)** (NEW)
  - Complete environment template with ~120 config variables
  - Momentum strategy settings with sane defaults
  - All safeguards documented with comments

### Domain Models

- **[src/polymarket_bot/models.py](src/polymarket_bot/models.py)**
  - Added `BookMetrics`: order book quality snapshot
  - Added `MomentumStrategySignal`: entry signal with both sides' eligibility
  - Added `MomentumPosition`: live position tracker with executable pricing
  - Added `MomentumTradeRecord`: completed trade for backtesting

### Strategy Logic

- **[src/polymarket_bot/feature_engine.py](src/polymarket_bot/feature_engine.py)** (NEW)
  - `FeatureEngine`: computes all features for entry/exit decisions
  - Book metrics, imbalance, depth, staleness
  - Entry eligibility checks for YES/NO sides
  - Chainlink/Price-to-Beat alignment scoring

- **[src/polymarket_bot/momentum_strategy.py](src/polymarket_bot/momentum_strategy.py)** (NEW)
  - `MomentumStrategyEngine`: pure rule-based decision making
  - `evaluate_entry_signal()`: check if market eligible
  - `evaluate_exit_signal()`: check for target/stop/forced exit
  - `create_position_from_signal()`: create position with executable entry
  - `close_position()`: finalize trade and generate record

### Execution & Persistence

- **[src/polymarket_bot/momentum_broker.py](src/polymarket_bot/momentum_broker.py)** (NEW)
  - `MomentumBroker`: paper trading simulator
  - `simulate_entry_fill()`: fill at executable best ask
  - `simulate_exit_fill()`: fill at executable best bid
  - Position lifecycle: create → track → close

- **[src/polymarket_bot/momentum_repository.py](src/polymarket_bot/momentum_repository.py)** (NEW)
  - `MomentumTradeRepository`: SQLite persistence
  - `save_trade()`: persist completed trades
  - `get_performance_summary()`: aggregate metrics
  - Queries for backtesting

- **[src/polymarket_bot/momentum_controller.py](src/polymarket_bot/momentum_controller.py)** (NEW)
  - `MomentumController`: orchestrator for full lifecycle
  - Integrates engine, broker, repository
  - `try_entry()`: attempt new position (respects cooldowns)
  - `execute_exit()`: close position and persist
  - State tracking (last exit time, loss flag)

### Backtesting & Analysis

- **[src/polymarket_bot/backtest_service.py](src/polymarket_bot/backtest_service.py)** (NEW)
  - `BacktestService`: analyze historical trades
  - Computes: entry count, target hits, stop losses, forced exits
  - **Key metric**: `success_rate_85_to_95_before_forced_exit`
  - Full PnL, win rate, drawdown statistics

- **[scripts/backtest_momentum.py](scripts/backtest_momentum.py)** (NEW)
  - CLI for backtest: `python scripts/backtest_momentum.py --db logs/momentum_trades.db --pretty`
  - Optional market filter: `--market-id <id>`

- **[scripts/momentum_bot_example.py](scripts/momentum_bot_example.py)** (NEW)
  - Example bot loop showing strategy integration
  - Demonstrates: discover → snapshot → signal → entry → exit flow

### Web API & Dashboard

- **[src/polymarket_bot/web/app.py](src/polymarket_bot/web/app.py)** (UPDATED)
  - Added `/api/v1/strategy/config`: get strategy configuration
  - Added `/api/v1/strategy/performance`: get summary metrics
  - Added `/api/v1/strategy/trades`: get recent closed trades
  - Added `/api/v1/backtest/run`: run backtest (optional market filter)

- **[src/polymarket_bot/web/static/index.html](src/polymarket_bot/web/static/index.html)** (UPDATED)
  - Added momentum strategy monitoring section
  - Shows entry/target/stop thresholds
  - Backtest button and run status
  - Performance summary and success rate display

- **[src/polymarket_bot/web/static/app.js](src/polymarket_bot/web/static/app.js)** (UPDATED)
  - `loadMomentumConfig()`: fetch and display strategy config
  - `loadMomentumPerformance()`: refresh performance metrics every 30s
  - Backtest button handler with live status feedback

### Order Book Helpers

- **[src/polymarket_bot/orderbook.py](src/polymarket_bot/orderbook.py)** (UPDATED)
  - Added `get_executable_entry_price()`: returns best ask
  - Added `get_executable_exit_price()`: returns best bid
  - Added `get_spread()`: ask - bid
  - Added `get_depth_top3_usd()`: sum of top 3 levels
  - Added `get_imbalance()`: bid/ask size imbalance
  - Added `is_book_fresh()`: staleness check

### Documentation

- **[README.md](README.md)** (UPDATED)
  - New "Momentum/Continuation Strategy (0.85 → 0.95)" section
  - Entry/exit logic explained
  - Configuration reference
  - Workflow: configure → paper mode → analyze → go live
  - Backtest commands and key metrics

### Tests

- **[tests/test_momentum_strategy.py](tests/test_momentum_strategy.py)** (NEW)
  - Test entry only triggers on best ask ≤0.85
  - Test entry blocked by high best ask
  - Test exit at target price ≥0.95
  - Test spread filters
  - Test feature engine metrics
  - Pytest fixtures for reuse

---

## Quick Start

### 1. Install & Configure

```bash
# Already in venv from previous setup
python -m pip install -q -r requirements.txt 2>/dev/null

# Copy env and edit momentum settings
copy .env.example .env
# Edit .env: set STRATEGY_ENABLED=true, adjust thresholds as desired
```

### 2. Run Paper Mode (Recommended First)

```powershell
# Terminal 1: Main bot loop
$env:PYTHONPATH = "src"
$env:POLY_TRADING_MODE = "paper"
python -m polymarket_bot.main

# Terminal 2: Web dashboard
$env:PYTHONPATH = "src"
uvicorn polymarket_bot.web.app:app --reload --port 8000
```

Then open http://localhost:8000 and watch the "Momentum Strategy" panel.

### 3. Analyze & Backtest

```bash
# View recent trades (JSON)
curl http://localhost:8000/api/v1/strategy/trades?limit=50

# Get performance summary
curl http://localhost:8000/api/v1/strategy/performance

# Run backtest with pretty output
python scripts/backtest_momentum.py --db logs/momentum_trades.db --pretty

# Backtest specific market
python scripts/backtest_momentum.py --db logs/momentum_trades.db --market-id <market-id>
```

### 4. Go Live (Advanced)

```powershell
# Edit .env
$env:POLY_TRADING_MODE = "live"
$env:POLY_PRIVATE_KEY = "<your-key>"
$env:POLY_FUNDER = "<your-address>"

# Start with small position sizes
$env:MAX_POSITION_USD = "5"
python -m polymarket_bot.main
```

---

## Key Configuration Variables

### Entry/Exit Thresholds

```env
ENTRY_THRESHOLD=0.85              # best ask must be ≤ this
TARGET_EXIT_THRESHOLD=0.95        # best bid must be ≥ for profit
STOP_LOSS_THRESHOLD=0.78          # best bid must be > this
```

### Order Book Guards

```env
MOMENTUM_MAX_SPREAD=0.03          # max (ask - bid)
MIN_ENTRY_SECONDS_TO_EXPIRY=75    # min seconds remaining
FORCED_EXIT_SECONDS=30            # force exit if this close to expiry
MIN_DEPTH_TOP3_USD=50             # min liquidity in top 3 levels
MAX_BOOK_STALENESS_MS=2500        # max age of book data
```

### Position Management

```env
MAX_POSITION_USD=25               # max notional per trade
POST_EXIT_COOLDOWN_SEC=20         # wait after normal exit
POST_LOSS_COOLDOWN_SEC=45         # longer wait after loss
```

### Oracle Alignment (Optional Filters)

```env
REQUIRE_CHAINLINK_ALIGNMENT=true  # require oracle alignment
USE_PRICE_TO_BEAT_FILTER=true     # require price-to-beat alignment
```

---

## Architecture

```
MomentumController (orchestrator)
├── MomentumStrategyEngine (rules)
│   └── FeatureEngine (feature computation)
├── MomentumBroker (paper execution)
└── MomentumTradeRepository (persistence)
    └── SQLite (logs/momentum_trades.db)
```

### Entry Flow

```
Market Snapshot
    ↓
FeatureEngine.compute_features()
    ↓ (executable prices, spreads, imbalance, etc.)
MomentumStrategyEngine.evaluate_entry_signal()
    ↓ (all yes/no eligibility checks)
MomentumController.try_entry()
    ↓ (create position, record it)
MomentumBroker tracks position
```

### Exit Flow

```
Current Position + Updated Snapshot
    ↓
MomentumStrategyEngine.evaluate_exit_signal()
    ↓ (target hit? stop loss? forced exit? time expired?)
MomentumController.execute_exit()
    ↓ (close position, get best bid exit price)
MomentumTradeRecord created
    ↓
MomentumTradeRepository.save_trade()
    ↓
SQLite (logs/momentum_trades.db)
    ↓
Email to backtest analysis
```

---

## Execution Modes

### Paper Mode (Default)

- **Entry**: Best ask for that side (if eligible)
- **Exit**: Best bid for that side (at target/stop/forced)
- **Fills**: Simulated instantly at executable prices
- **Database**: All trades recorded in `logs/momentum_trades.db`
- **Risk**: Virtual, no real funds

### Live Mode

- **Entry**: Same logic, but real orders sent to exchange
- **Exit**: Real orders at best available prices
- **Fills**: Query exchange for actual fills
- **Safety**: Respects all guards, kill-switches, cooldowns
- **Risk**: Real funds (start with `MAX_POSITION_USD` ≤ $5)

---

## Backtest Output (Key Metrics)

Run: `python scripts/backtest_momentum.py --db logs/momentum_trades.db --pretty`

```json
{
  "total_signals": 150,
  "total_entries": 120,
  "total_target_hits": 85,
  "total_stop_losses": 25,
  "total_forced_exits": 10,
  "reached_target_before_forced": 85,
  "success_rate_85_to_95_before_forced_exit": 0.708,
  "avg_time_to_exit_sec": 45.3,
  "avg_entry_price": 0.845,
  "avg_target_hit_exit_price": 0.952,
  "avg_forced_exit_price": 0.891,
  "avg_stop_loss_exit_price": 0.765,
  "total_pnl_usd": 1234.56,
  "total_fees_usd": 12.34,
  "total_net_pnl_usd": 1222.22,
  "winner_count": 85,
  "loser_count": 35,
  "win_rate": 0.708,
  "avg_winner_usd": 18.5,
  "avg_loser_usd": -12.3,
  "max_drawdown_usd": -45.0,
  "max_win_usd": 125.0,
  "min_loss_usd": -50.0
}
```

**Most Important**: `success_rate_85_to_95_before_forced_exit` = % of entries that reached target before forced exit

---

## Testing

```bash
# Run all tests
$env:PYTHONPATH = "src"
pytest tests/test_momentum_strategy.py -v

# Run specific test
pytest tests/test_momentum_strategy.py::test_entry_only_triggers_on_best_ask_below_threshold -v
```

---

## Important Notes

1. **Executable Prices Only**: Entry/exit NEVER use midpoint, screen price, or model predictions. Only live orderbook best bid/ask.

2. **Paper Mode is Default**: No live trading without explicit `.env` configuration.

3. **Cooldowns are Enforced**: After exit, must wait before new entry. After loss, wait longer.

4. **All Trades Persisted**: Every entry and exit is recorded in SQLite for backtesting and replay.

5. **Single Position Per Market**: Cannot have multiple concurrent positions for same market.

6. **Spread & Staleness Gates**: Orders rejected if book is stale or spread too wide.

7. **Forced Exit Time Stop**: Automatically exits if ≤30sec to expiry (configurable).

8. **No Hard Guarantees**: Local passive enforcement only; exchange may fill at worse prices.

---

## Troubleshooting

### No trades recorded

- Check `logs/momentum_trades.db` exists
- Verify `STRATEGY_ENABLED=true` in `.env`
- Check `ENTRY_THRESHOLD` and other thresholds not too strict
- Monitor logs for block reasons

### Backtest returns 0 trades

- Run bot in paper mode first to generate trades
- Trades must complete (`exit_timestamp` must be set) to appear in summary

### "Spread too wide" blocks

- Reduce `MOMENTUM_MAX_SPREAD` or wait for tighter markets

### Dashboard not updating

- Check API health: `curl http://localhost:8000/api/v1/strategy/config`
- Ensure FastAPI app running: `ps aux | grep uvicorn`

---

## Next Steps

1. **Paper Trade**: Run in paper mode for 24-48 hours
2. **Analyze**: Use backtest script to evaluate success rate
3. **Tune**: Adjust `ENTRY_THRESHOLD`, `TARGET_EXIT_THRESHOLD`, spread/depth guards
4. **Go Live Small**: Start with `MAX_POSITION_USD = 5`
5. **Monitor**: Watch logs, dashboard, and pnl realtime
6. **Scale**: Gradually increase position size as confidence grows

---

## API Endpoints Quick Reference

```
GET  /api/v1/strategy/config           # Get strategy configuration
GET  /api/v1/strategy/performance      # Get performance summary
GET  /api/v1/strategy/trades?limit=100 # Get recent trades
POST /api/v1/backtest/run              # Run backtest (optional ?market_id=<id>)
```

---

**Built**: March 2026  
**Strategy**: Momentum/Continuation (Entry ≤0.85 → Target ≥0.95)  
**Execution**: Paper (default) + Live modes  
**Database**: SQLite (logs/momentum_trades.db)  
**Dashboard**: http://localhost:8000

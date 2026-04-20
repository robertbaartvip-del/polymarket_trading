# Momentum Strategy Integration Checklist

Use this checklist to integrate the momentum strategy into your bot loop.

## Pre-Integration Setup

- [ ] All momentum modules exist and import cleanly

  ```bash
  python -c "from polymarket_bot.momentum_controller import MomentumController; print('✓ Imports OK')"
  ```

- [ ] Database directory exists

  ```bash
  mkdir -p logs
  ```

- [ ] `.env` file configured with momentum settings

  ```bash
  copy .env.example .env
  # Edit .env and set STRATEGY_ENABLED=true
  ```

- [ ] Run unit tests
  ```bash
  pytest tests/test_momentum_strategy.py -v
  ```

---

## Integration Pattern

### Option A: Use MomentumController (Recommended)

```python
from polymarket_bot.config import load_settings
from polymarket_bot.momentum_controller import MomentumController
from polymarket_bot.logger import setup_logger

async def main():
    # Load settings
    settings = load_settings()
    logger = setup_logger()

    # Initialize controller
    momentum = MomentumController(
        settings=settings.momentum_strategy,
        db_path="logs/momentum_trades.db",
        is_live=(settings.execution.mode == "live")
    )

    # Main loop
    while True:
        # Get market snapshot + spot price + oracle data
        snapshot = await market_client.get_orderbook(market_id)
        spot = await spot_client.get_btc_price()
        price_to_beat = snapshot.price_to_beat  # from gamma API
        chainlink_ref = await oracle_client.get_btc_price()

        # 1. Evaluate entry signal
        signal = momentum.evaluate_market(
            market_snapshot=snapshot,
            spot_snapshot=spot,
            price_to_beat=price_to_beat,
            chainlink_reference=chainlink_ref
        )

        # 2. Update existing position (fills, PnL, time checks)
        position = momentum.update_position(snapshot)

        # 3. Check for exit condition
        should_exit, reason = momentum.evaluate_exit(snapshot)

        # 4. Execute exit if needed
        if should_exit:
            completed_trade = momentum.execute_exit(snapshot, reason)
            logger.info(f"Exited {reason}: ${completed_trade.pnl_usd} PnL")

        # 5. Try entry if signal and no position
        elif not position and signal.recommended_side:
            try:
                new_position = momentum.try_entry(
                    market_snapshot=snapshot,
                    side=signal.recommended_side,
                    size=1000  # $1000 notional
                )
                if new_position:
                    logger.info(f"Entered {new_position.side} at ${new_position.entry_executable_price}")
            except Exception as e:
                logger.error(f"Entry failed: {e}")

        # 6. Get performance metrics (optional, for logging/dashboard)
        perf = momentum.get_performance_summary()
        logger.debug(f"Perf: {perf['total_trades']} trades, {perf['win_rate']:.0%} win rate")

        await asyncio.sleep(5)  # Loop every 5 seconds

if __name__ == "__main__":
    asyncio.run(main())
```

### Option B: Use Individual Components (Advanced)

```python
from polymarket_bot.momentum_strategy import MomentumStrategyEngine
from polymarket_bot.feature_engine import FeatureEngine
from polymarket_bot.momentum_broker import MomentumBroker
from polymarket_bot.momentum_repository import MomentumTradeRepository

async def main():
    # Initialize components
    engine = MomentumStrategyEngine(settings.momentum_strategy)
    feature_engine = FeatureEngine()
    broker = MomentumBroker()
    repository = MomentumTradeRepository("logs/momentum_trades.db")

    while True:
        snapshot = await market_client.get_orderbook(market_id)
        spot = await spot_client.get_btc_price()

        # 1. Compute features
        features = feature_engine.compute_features(
            market_snapshot=snapshot,
            spot_snapshot=spot,
            price_to_beat=snapshot.price_to_beat,
            chainlink_reference=await oracle.get_btc_price(),
            book_last_update_ms=int(time.time() * 1000) - snapshot.updated_at
        )

        # 2. Evaluate signal
        signal = engine.evaluate_entry_signal(snapshot, spot, snapshot.price_to_beat, chainlink)

        # 3. Try entry
        if signal.yes_eligible or signal.no_eligible:
            position = engine.create_position_from_signal(
                signal,
                side="YES" if signal.yes_eligible else "NO",
                size=1000,
                market_snapshot=snapshot
            )
            broker.record_position(position)

        # 4. Evaluate exit
        active_position = broker.get_active_position(market_id)
        if active_position:
            should_exit, reason = engine.evaluate_exit_signal(active_position, snapshot)
            if should_exit:
                trade = engine.close_position(
                    position=active_position,
                    exit_reason=reason,
                    exit_price=snapshot.best_bid if active_position.side == "YES" else snapshot.best_bid,
                    market_snapshot=snapshot
                )
                repository.save_trade(trade)

        await asyncio.sleep(5)
```

---

## Configuration Checklist

### Minimum Required (for entry to trigger)

- [ ] `STRATEGY_ENABLED=true`
- [ ] `ENTRY_THRESHOLD=0.85` (or your chosen entry price)
- [ ] `TARGET_EXIT_THRESHOLD=0.95` (or your chosen target)
- [ ] `STOP_LOSS_THRESHOLD=0.78` (or your chosen stop)
- [ ] Market has liquidity at these levels

### Recommended (guards & safety)

- [ ] `MOMENTUM_MAX_SPREAD=0.03` (rejects stale books)
- [ ] `MIN_ENTRY_SECONDS_TO_EXPIRY=75` (avoids illiquid close-to-expiry)
- [ ] `FORCED_EXIT_SECONDS=30` (auto-exit near expiry)
- [ ] `MIN_DEPTH_TOP3_USD=50` (minimum liquidity)
- [ ] `MAX_BOOK_STALENESS_MS=2500` (book freshness gate)

### Advanced (oracle alignment)

- [ ] `REQUIRE_CHAINLINK_ALIGNMENT=true` (if you have chainlink oracle)
- [ ] `USE_PRICE_TO_BEAT_FILTER=true` (if market has price_to_beat)
- [ ] Ensure oracle data sources are reliable

### Position Management

- [ ] `MAX_POSITION_USD=25` (start small, ~$5 for paper testing)
- [ ] `POST_EXIT_COOLDOWN_SEC=20` (prevents quick re-entries)
- [ ] `POST_LOSS_COOLDOWN_SEC=45` (prevents revenge trading after losses)

---

## Testing Workflow

### 1. Verify Imports

```bash
python -c "from polymarket_bot.momentum_controller import MomentumController; print('✓')"
```

### 2. Run Unit Tests

```bash
pytest tests/test_momentum_strategy.py -v
```

Expected output:

```
test_entry_only_triggers_on_best_ask_below_threshold PASSED
test_entry_blocked_by_high_best_ask PASSED
test_exit_at_target_price PASSED
test_feature_engine_computes_book_metrics PASSED
test_strategy_honors_spread_limit PASSED
```

### 3. Paper Trade (24 hours)

```powershell
$env:POLY_TRADING_MODE = "paper"
$env:STRATEGY_ENABLED = "true"
$env:MAX_POSITION_USD = "25"
python -m polymarket_bot.main

# In another terminal
$env:PYTHONPATH = "src"
uvicorn polymarket_bot.web.app:app --port 8000
# Open http://localhost:8000
```

### 4. Analyze Results

```bash
python scripts/backtest_momentum.py --db logs/momentum_trades.db --pretty
```

Key metric: `success_rate_85_to_95_before_forced_exit`

- **Expected**: 60-75% for well-tuned strategy
- **If < 50%**: Entry threshold may be too aggressive
- **If > 80%**: You may be missing opportunities

### 5. Go Live (After Validation)

```powershell
$env:POLY_TRADING_MODE = "live"
$env:MAX_POSITION_USD = "5"  # Start very small
python -m polymarket_bot.main
```

---

## Monitoring Checklist

### Dashboard

- [ ] Momentum config section loads
- [ ] Performance metrics update every 30s
- [ ] Backtest button responds

### Logs

- [ ] Check `logs/momentum_trades.db` exists and grows
- [ ] Position entry logged: `"Entered YES/NO at $X.XX"`
- [ ] Exit logged: `"Exited {reason}"`

### API Health

```bash
curl http://localhost:8000/api/v1/strategy/config
curl http://localhost:8000/api/v1/strategy/performance
curl http://localhost:8000/api/v1/strategy/trades?limit=5
```

All should return JSON (200 OK).

---

## Troubleshooting

| Problem                      | Check                                 | Solution                                                             |
| ---------------------------- | ------------------------------------- | -------------------------------------------------------------------- |
| No trades recorded           | `logs/momentum_trades.db` exists?     | Run bot, check `STRATEGY_ENABLED=true`                               |
| Entry never triggers         | Best ask > 0.85?                      | Lower `ENTRY_THRESHOLD` or wait for better price                     |
| "Spread too wide" blocks all | Book spread > 0.03?                   | Increase `MOMENTUM_MAX_SPREAD` or wait for tighter market            |
| Position never exits         | Exit prices never hit?                | Adjust `TARGET_EXIT_THRESHOLD` lower or `STOP_LOSS_THRESHOLD` higher |
| Database locked              | Running multiple bot instances?       | Stop extra instances, ensure single bot process                      |
| Import errors                | Updated code but `__pycache__` stale? | `rm -r src/__pycache__` then retry                                   |

---

## Performance Metrics Reference

| Metric                                     | Meaning                                          | Target                      |
| ------------------------------------------ | ------------------------------------------------ | --------------------------- |
| `total_entries`                            | Number of positions opened                       | Depends on market activity  |
| `total_target_hits`                        | Positions exited at ≥0.95 with profit            | Max possible                |
| `total_stop_losses`                        | Positions hit stop at ≤0.78                      | Minimize                    |
| `total_forced_exits`                       | Positions exited due to time                     | Depends on setup            |
| `reached_target_before_forced`             | Target hit before 30s forced exit                | Ideally = target_hits       |
| `success_rate_85_to_95_before_forced_exit` | Of entries, % that hit target before forced exit | **65-75% good**             |
| `win_rate`                                 | Of all exits, % profitable                       | **60-70% acceptable**       |
| `total_pnl_usd`                            | Absolute profit/loss                             | Positive is good            |
| `roi`                                      | Return on average position size                  | 10-20% monthly is excellent |

---

## Production Readiness Checklist

Before going live, verify:

- [ ] Paper trading success rate ≥ 60%
- [ ] At least 100 trades recorded for statistical significance
- [ ] Max drawdown < 10% of average position size
- [ ] No import errors or crashes in 24hr paper test
- [ ] Dashboard loads and updates correctly
- [ ] All three exit paths working: target hit, stop hit, forced exit
- [ ] Cooldown logic prevents revenge trading (check logs)
- [ ] Position sizes start very small ($1-5 vs max $25)
- [ ] Emergency stop mechanism tested (kill bot, restart)
- [ ] Monitoring alerts set up (email/slack on big losses)

---

## Rollback / Disable

If strategy misbehaves:

```bash
# Immediately disable
# Edit .env: STRATEGY_ENABLED=false
# Restart bot
python -m polymarket_bot.main

# Or kill all positions (force exit):
# Set FORCED_EXIT_SECONDS=0 and restart
# Bot will exit everything on first loop
```

---

## Support

For detailed docs: See [MOMENTUM_STRATEGY.md](MOMENTUM_STRATEGY.md)  
For API reference: See [src/polymarket_bot/momentum_controller.py](src/polymarket_bot/momentum_controller.py)  
For example: See [scripts/momentum_bot_example.py](scripts/momentum_bot_example.py)

---

**Estimated Integration Time**: 30 minutes (copy pattern from Option A)  
**Estimated Paper Testing**: 24-48 hours  
**Estimated Go-Live Prep**: 1 week

Good luck! 🚀

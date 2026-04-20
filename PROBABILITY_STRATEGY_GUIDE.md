# Probability-Based Strategy Refactor - Migration Guide

**Date:** April 20, 2026  
**Version:** 1.0  
**Status:** Alpha - Placeholder for external price feeds

---

## Overview

This refactor converts the Polymarket BTC 5-minute bot from a simple directional/momentum strategy into a **probability-based fair value strategy** that:

1. **Computes market features** - price_to_beat, z-score, volatility, book imbalance, lead signals
2. **Models fair value probabilities** - uses sigmoid from z-score, lead gap, drift, and book imbalance
3. **Calculates edges** - fair value minus executable price, minus fees, slippage, and uncertainty buffer
4. **Executes intelligently** - entry only when edge > threshold, exit on edge collapse or forced expiry
5. **Tracks per-window exposure** - limits position sizing per 5-minute market window
6. **Maintains compatibility** - existing contrarian and momentum strategies still work

---

## What Changed

### New Files

| File                        | Purpose                                                    |
| --------------------------- | ---------------------------------------------------------- |
| `probability_model.py`      | Fair value computation, edge calculation, entry/exit logic |
| `probability_strategy.py`   | Main strategy class, order generation                      |
| `test_probability_model.py` | Tests for probability model                                |
| `test_feature_builder.py`   | Tests for market feature computation                       |

### Modified Files

| File                | Changes                                                                          |
| ------------------- | -------------------------------------------------------------------------------- |
| `config.py`         | Added `ProbabilityStrategySettings` dataclass + parsing                          |
| `models.py`         | Added `MarketFeatures` dataclass; extended `TradeSignal` with probability fields |
| `feature_engine.py` | Added `FeatureBuilder` class for probability strategy                            |
| `orderbook.py`      | Added stub methods: `get_chainlink_price()`, `get_binance_price()`               |
| `risk.py`           | Added `WindowRiskState` + window exposure tracking                               |
| `main.py`           | Added `_probability_trading_loop()` handler                                      |

### No Changes (Backward Compatible)

- `execution.py` - Order placement unchanged
- `controls.py` - Guards unchanged
- `market_discovery.py` - Discovery unchanged
- `strategy.py`, `momentum_strategy.py` - Legacy strategies untouched

---

## New Configuration

### Environment Variables

Add to `.env` to enable and configure the probability strategy:

```bash
# Enable probability strategy (default: false)
PROB_STRATEGY_ENABLED=true

# Strategy mode: MAKER_EARLY or THRESHOLD_LATE
PROB_STRATEGY_MODE=THRESHOLD_LATE

# Probability computation weights
PROB_SIGMOID_ALPHA=0.3           # Weight on z-score
PROB_SIGMOID_BETA=0.1            # Weight on lead gap (bps)
PROB_SIGMOID_GAMMA=0.05          # Weight on drift
PROB_SIGMOID_DELTA=0.2           # Weight on book imbalance

# Entry thresholds
PROB_MIN_EDGE_BPS=15.0           # Min edge after all costs (bps)
PROB_UNCERTAINTY_BUFFER_BPS=5.0  # Additional uncertainty buffer
PROB_MIN_Z_ABS_FOR_ENTRY=1.0     # Min |z| for entry
PROB_MIN_PROBABILITY=0.55        # Min p_up or p_down

# Execution rules
PROB_MAX_SPREAD_BPS=30.0         # Max spread (bps)
PROB_MIN_TOP_DEPTH_USD=25.0      # Min top level liquidity
PROB_MAX_BOOK_STALENESS_MS=2500  # Max book age (ms)
PROB_MIN_IMBALANCE_ABS=0.05      # Min |imbalance|

# Timing rules
PROB_FINAL_SECONDS_NO_ENTRY=8    # No entries in final N seconds
PROB_EARLY_WINDOW_MAKER_FIRST_SECONDS=120  # Early window size
PROB_MAX_HOLD_SECONDS=240        # Max position hold time

# Window/exposure tracking
PROB_MAX_WINDOW_EXPOSURE_USD=500.0  # Max notional per window
PROB_MAX_CONSECUTIVE_LOSSES=3       # Stop after N consecutive losses

# Price feeds (TODO: real integration)
PROB_CHAINLINK_TIMEOUT_SECONDS=60
PROB_BINANCE_TIMEOUT_SECONDS=10
```

---

## Decision Formulas

### Fair Value Probability

```
z = (chainlink - price_to_beat) / remaining_vol

pre_probability = sigmoid(
  alpha * z
  + beta * (lead_gap_bps / 10000)
  + gamma * (drift_bps / 10000)
  + delta * book_imbalance
)

p_up = pre_probability
p_down = 1 - pre_probability
```

### Edge Computation

```
gross_edge_bps = (fair_value - executable_price) / executable_price * 10000

total_cost_bps = fee_bps + slippage_bps + uncertainty_buffer_bps

edge_bps = gross_edge_bps - total_cost_bps

profitable = edge_bps >= min_edge_bps
```

### Entry Conditions

Entry is allowed only if ALL of the following pass:

1. **Edge:** `edge_bps >= min_edge_bps`
2. **Z-score:** `|z_score| >= min_z_abs_for_entry`
3. **Probability:** `max(p_up, p_down) >= min_probability`
4. **Spread:** `spread_bps <= max_spread_bps`
5. **Depth:** `top_depth_usd >= min_top_depth_usd`
6. **Staleness:** `staleness_ms <= max_book_staleness_ms`
7. **Imbalance:** `|imbalance| >= min_imbalance_abs`
8. **Timing:** `seconds_to_expiry >= final_seconds_no_entry`

### Exit Conditions

Position exits when ANY of the following occur:

1. **Edge collapse:** `edge_bps < 0`
2. **Forced expiry:** `seconds_to_expiry <= 2.0`
3. **Max hold:** `seconds_held >= max_hold_seconds`

---

## Strategy Modes

### MAKER_EARLY

- Always use post-only (limit) orders
- Strict entry filters
- Suitable for shallow entry windows
- Best with good maker rebates

### THRESHOLD_LATE

- Post-only in first N seconds, then allow taker
- Relaxed entry as time progresses
- Better fill probability
- Recommended for tighter windows

---

## Quick Start

### 1. Enable Probability Strategy

```bash
# Edit .env
PROB_STRATEGY_ENABLED=true
PROB_STRATEGY_MODE=THRESHOLD_LATE
STRATEGY_ENABLED=false           # Disable contrarian if desired
```

### 2. Configure Thresholds

Start conservative:

```bash
PROB_MIN_EDGE_BPS=20.0           # Higher = more selective
PROB_MIN_Z_ABS_FOR_ENTRY=1.5     # Wait for clear signal
PROB_MIN_PROBABILITY=0.58        # Higher threshold
```

### 3. Run in Paper Mode

```bash
POLY_TRADING_MODE=paper
python -m polymarket_bot.main
```

Watch logs for:

```
strategy=probability mode=THRESHOLD_LATE live=False
trade_signal market=... side=UP price=0.5200 edge=23.4bps
```

### 4. Validate with Tests

```bash
# Run probability model tests
pytest tests/test_probability_model.py -v

# Run feature builder tests
pytest tests/test_feature_builder.py -v

# Run all tests
pytest tests/ -v
```

### 5. Deploy to Live (When Ready)

```bash
POLY_TRADING_MODE=live
POLY_LIVE_CONFIRM=YES
POLY_PRIVATE_KEY=...
POLY_FUNDER=...
python -m polymarket_bot.main
```

---

## Known Limitations & TODO

### Price Feeds

**Current:** Chainlink and Binance price methods return `None` (placeholder)

**TODO:** Implement real feed integrations:

- Chainlink: Query Pyth Network or on-chain oracle
- Binance: REST API call to `/api/v3/ticker/price?symbol=BTCUSDT`

```python
# In orderbook.py, implement these:
async def get_chainlink_price(product_id: str = "BTC-USD") -> tuple[float | None, datetime | None]:
    # Call Pyth Network API or on-chain oracle
    pass

async def get_binance_price(product_id: str = "BTCUSDT") -> tuple[float | None, datetime | None]:
    # Call Binance REST API
    pass
```

### Feature Adjustments

Current volatility model is simplified. Monitor and adjust:

```python
# In feature_engine.py, class FeatureBuilder
_compute_realized_vol()   # May need window size tuning
_compute_remaining_vol()  # May need scaling factor tuning
```

### Edge Estimation

Fee and slippage hardcoded in `probability_strategy.py`:

```python
fee_bps = 2.0      # TODO: use actual maker/taker fee
slippage_bps = 5.0 # TODO: calibrate for Polymarket
```

---

## Backward Compatibility

### Running Both Strategies

You can run the old contrarian strategy alongside probability:

```bash
# In .env
STRATEGY_ENABLED=true            # Legacy contrarian
STRATEGY_ENABLED=true            # Momentum (if configured)
PROB_STRATEGY_ENABLED=true       # New probability strategy
```

The `run()` function prioritizes in this order:

1. **Probability** (if enabled)
2. **Momentum** (if enabled)
3. **Contrarian** (default)

### Disabling New Strategy

To revert to momentum/contrarian only:

```bash
PROB_STRATEGY_ENABLED=false
# (or just don't set it - defaults to false)
```

---

## Testing & Validation

### Unit Tests

```bash
# Probability model
pytest tests/test_probability_model.py::TestSigmoid -v
pytest tests/test_probability_model.py::TestFairValue -v
pytest tests/test_probability_model.py::TestEdge -v
pytest tests/test_probability_model.py::TestEntryConditions -v

# Feature builder
pytest tests/test_feature_builder.py::TestComputeFeatures -v

# All probability tests
pytest tests/test_probability_model.py tests/test_feature_builder.py -v
```

### Paper Mode Validation

```bash
# 1. Run in paper mode for 24 hours
POLY_TRADING_MODE=paper
PROB_STRATEGY_ENABLED=true
python -m polymarket_bot.main

# 2. Monitor logs for:
#   - Entry reasons (edge, z-score, probability, etc.)
#   - Exit reasons (edge collapse, forced expiry, etc.)
#   - Entry rejection reasons (guides tuning)

# 3. Analyze trade journal:
cat logs/trades.jsonl | jq '.[] | select(.event=="entry")' | wc -l
cat logs/trades.jsonl | jq '.[] | select(.event=="exit" and .pnl > 0)' | wc -l
```

### Metrics to Track

- **Entry rate:** trades per 100 markets discovered
- **Win rate:** closed positions with positive P&L
- **Avg edge at entry:** mean edge_bps at entry
- **Avg hold time:** seconds held before exit

---

## Performance Tuning

### Increase Entry Frequency

Lower these thresholds:

```bash
PROB_MIN_EDGE_BPS=10.0              # From 15
PROB_MIN_Z_ABS_FOR_ENTRY=0.8        # From 1.0
PROB_MIN_PROBABILITY=0.53           # From 0.55
PROB_MAX_SPREAD_BPS=40.0            # From 30
```

### Decrease Entry Frequency

Raise these:

```bash
PROB_MIN_EDGE_BPS=25.0              # From 15
PROB_MIN_Z_ABS_FOR_ENTRY=1.5        # From 1.0
PROB_MIN_PROBABILITY=0.60           # From 0.55
PROB_MAX_SPREAD_BPS=20.0            # From 30
```

### Adjust Per-Window Risk

```bash
PROB_MAX_WINDOW_EXPOSURE_USD=300.0  # Conservative
PROB_MAX_WINDOW_EXPOSURE_USD=1000.0 # Aggressive
```

---

## Troubleshooting

### No Trades Generated

Check:

1. `PROB_STRATEGY_ENABLED=true` in `.env`
2. `PROB_STRATEGY_MODE` is valid (MAKER_EARLY or THRESHOLD_LATE)
3. Logs for rejection reasons: `skip_trade market=... reason=...`
4. Thresholds too tight: try lowering `min_edge_bps`, `min_z_abs_for_entry`

### Trades Exit Immediately

Check:

1. `PROB_FINAL_SECONDS_NO_ENTRY` not too short
2. Edge calculation: verify fees + slippage estimates are accurate
3. Book staleness: verify orderbook is fresh (`staleness_ms < 2500`)

### Poor P&L

Check:

1. Edge model: validate fee + slippage assumptions match reality
2. Volatility: monitor realized vs. estimated
3. Book imbalance: ensure it correlates with actual moves
4. Drift: z-score model may need recalibration

---

## Code Examples

### Enabling Probability Strategy Programmatically

```python
from polymarket_bot.config import load_settings
from polymarket_bot.probability_strategy import ProbabilityStrategy

settings = load_settings()
if settings.probability_strategy.enabled:
    strategy = ProbabilityStrategy(settings.probability_strategy)
    decision = await strategy.analyze(snapshot, spot_samples, chainlink, binance)
    if decision.signal:
        print(f"Entry signal: {decision.signal.buy_label} @ {decision.signal.entry_price}")
```

### Computing Features Manually

```python
from polymarket_bot.feature_engine import FeatureBuilder

builder = FeatureBuilder()
features = builder.compute_features(
    snapshot=market_snapshot,
    spot_samples=historical_prices,
    chainlink_price=50123.45,
    binance_price=50130.00,
)

print(f"Z-score: {features.z_score:.2f}")
print(f"Lead gap: {features.lead_gap_bps:.1f} bps")
print(f"Book imbalance: {features.book_imbalance:.3f}")
```

### Computing Edge

```python
from polymarket_bot.probability_model import ProbabilityModel

model = ProbabilityModel(settings.probability_strategy)
edge = model.compute_edge(
    fair_value=0.55,
    executable_price=0.50,
    estimated_fee_bps=2.0,
    estimated_slippage_bps=5.0,
)

if edge.profitable:
    print(f"Edge: {edge.edge_bps:.1f} bps")
else:
    print(f"No edge (negative): {edge.edge_bps:.1f} bps")
```

---

## Additional Resources

- **Sigmoid function:** https://en.wikipedia.org/wiki/Sigmoid_function
- **Z-score:** https://en.wikipedia.org/wiki/Standard_score
- **Volatility estimation:** https://en.wikipedia.org/wiki/Volatility_(finance)
- **Options pricing:** Black-Scholes uses similar z-score approach

---

## Support & Questions

For issues or questions:

1. Check logs for `skip_trade` reasons and rejection codes
2. Run unit tests: `pytest tests/test_probability_model.py -v`
3. Review decision diagnostics in trade journal
4. Adjust thresholds and re-test in paper mode

---

**End of Migration Guide**

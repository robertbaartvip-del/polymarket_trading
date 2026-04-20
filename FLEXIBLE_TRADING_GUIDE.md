# Flexible BTC 5-Minute Trading Framework

A modular, configurable trading system for Polymarket BTC 5-minute markets with pre-built profiles and full customization support.

## Quick Start

### List All Available Profiles

```powershell
python scripts/run_flexible_trader.py --list
```

### Run with a Profile (Paper Mode)

```powershell
# Momentum strategy (default)
python scripts/run_flexible_trader.py --profile momentum

# Conservative low-drawdown
python scripts/run_flexible_trader.py --profile conservative

# Aggressive growth
python scripts/run_flexible_trader.py --profile aggressive

# Quick scalping
python scripts/run_flexible_trader.py --profile scalp

# Mean-reversion contrarian
python scripts/run_flexible_trader.py --profile contrarian
```

### Override Profile Settings

```powershell
# Use momentum mode but conservative risk
python scripts/run_flexible_trader.py --profile momentum --risk conservative

# Use contrarian mode but aggressive risk
python scripts/run_flexible_trader.py --profile contrarian --risk aggressive
```

### Run in Live Mode

```powershell
python scripts/run_flexible_trader.py --profile conservative --live
```

---

## Built-In Trading Profiles

### 1. **MOMENTUM** (Default Recommended)

- **Best For**: Trending markets with clear directional bias
- **Entry**: 0.80 - 0.90 price range, requires momentum confirmation
- **Exit**: 0.95 profit target, 0.78 stop loss
- **Position**: 100 shares base, $500 max risk
- **Edge**: Trend-following, moderate risk/reward

```
Entry Requirements:
├─ Price: 0.80 - 0.90
├─ Imbalance: > 15%
├─ Spread: < 1.5bps
├─ Book Depth: > $750
└─ Momentum: Last 30 seconds

Exit Triggers:
├─ Profit Target: 0.95
├─ Stop Loss: 0.78
├─ Time Exit: 120 seconds
└─ Partial Exits: 0.92 (30%), 0.95 (70%)
```

---

### 2. **CONTRARIAN** (Mean Reversion)

- **Best For**: Range-bound choppy markets, fade extremes
- **Entry**: 0.50 - 0.52 (midpoint), only on extreme imbalance
- **Exit**: 0.90 profit target, 0.35 stop loss
- **Position**: 75 shares base, $375 max risk
- **Edge**: Counter-trend, reversion to mean

```
Entry Requirements:
├─ Price: 0.50 - 0.52 (neutral zone)
├─ Imbalance: > 25% (extreme)
├─ Spread: < 2bps
├─ Book Depth: > $500
└─ No momentum required

Exit Triggers:
├─ Profit Target: 0.90 (large)
├─ Stop Loss: 0.35 (tight)
├─ Time Exit: 180 seconds
└─ Partial Exits: 0.70 (50%), 0.90 (50%)
```

---

### 3. **SCALP** (Micro Moves)

- **Best For**: High liquidity, tight spreads (liquid 5-min markets)
- **Entry**: 0.85 - 0.90, quick momentum trigger
- **Exit**: 0.88 profit target, 0.83 stop loss
- **Position**: 200 shares base, $300 max risk
- **Edge**: High win rate from small moves

```
Entry Requirements:
├─ Price: 0.85 - 0.90
├─ Imbalance: > 10% (low threshold)
├─ Spread: < 1bp (very tight)
├─ Book Depth: > $1000 (deep)
└─ Momentum: Last 10 seconds (fast)

Exit Triggers:
├─ Profit Target: 0.88 (+3%)
├─ Stop Loss: 0.83 (-2%)
├─ Time Exit: 60 seconds (quick)
└─ Partial Exits: 0.87 (50%), 0.88 (50%)
```

---

### 4. **CONSERVATIVE** (Low Drawdown)

- **Best For**: Beginners, protection-focused trading
- **Entry**: 0.82 - 0.88, strict entry filters
- **Exit**: 0.92 profit target, 0.75 stop loss
- **Position**: 50 shares base, $250 max risk
- **Edge**: High win rate, minimal losses

```
Entry Requirements:
├─ Price: 0.82 - 0.88 (sweet spot)
├─ Imbalance: > 20% (strong)
├─ Spread: < 1.0bp (very tight)
├─ Book Depth: > $1200 (deep)
└─ Momentum: Last 45 seconds (confirmed)

Exit Triggers:
├─ Profit Target: 0.92 (+10%)
├─ Stop Loss: 0.75 (-7%)
├─ Time Exit: 90 seconds
└─ Partial Exits: 0.90 (40%), 0.92 (60%)
```

---

### 5. **AGGRESSIVE** (Growth)

- **Best For**: Risk tolerance, growth seeking
- **Entry**: 0.75 - 0.95 (wide range, fast trigger)
- **Exit**: 1.00 profit target, 0.65 stop loss
- **Position**: 300 shares base, $800 max risk
- **Edge**: High reward capture, accepts higher drawdown

```
Entry Requirements:
├─ Price: 0.75 - 0.95 (wide)
├─ Imbalance: > 10% (low bar)
├─ Spread: < 2.5bps
├─ Book Depth: > $300 (loose)
└─ Momentum: Last 20 seconds (fast)

Exit Triggers:
├─ Profit Target: 1.00 (max)
├─ Stop Loss: 0.65 (-10%)
├─ Time Exit: 150 seconds
└─ Partial Exits: 0.88 (20%), 0.95 (50%), 1.00 (30%)
```

---

## Custom Profile Creation

### In Code

```python
from polymarket_bot.flexible_trader import TradeProfile, TradeMode, RiskLevel, EntryRules, ExitRules, PositionSizing

my_profile = TradeProfile(
    name="my_strategy",
    mode=TradeMode.MOMENTUM,
    risk_level=RiskLevel.MODERATE,
    description="My custom strategy",
    entry_rules=EntryRules(
        price_threshold_min=0.80,
        price_threshold_max=0.90,
        min_imbalance=0.15,
        max_spread=0.015,
        min_depth_usd=750.0,
        require_momentum=True,
    ),
    exit_rules=ExitRules(
        profit_target=0.95,
        stop_loss=0.78,
        time_based_exit_seconds=120,
        partial_profit_levels=[(0.92, 0.30), (0.95, 0.70)],
    ),
    position_sizing=PositionSizing(
        base_size=100.0,
        max_position_usd=500.0,
        kelly_fraction=0.25,
    ),
)

my_profile.validate()  # Check configuration
```

### Register Custom Profile

```python
# In flexible_trader.py, add to AVAILABLE_PROFILES dict
AVAILABLE_PROFILES["my_strategy"] = my_profile

# Then run via CLI
python scripts/run_flexible_trader.py --profile my_strategy
```

---

## Configuration Parameters Explained

### Entry Rules

| Parameter               | Range      | Meaning                                            |
| ----------------------- | ---------- | -------------------------------------------------- |
| `price_threshold_min`   | 0.0 - 1.0  | Don't buy below this price                         |
| `price_threshold_max`   | 0.0 - 1.0  | Don't buy above this price                         |
| `min_imbalance`         | 0.0 - 1.0  | Min order book imbalance (0.15 = 15% weighted vol) |
| `max_spread`            | 0.0 - 0.05 | Max bid-ask spread tolerance                       |
| `min_depth_usd`         | $ amount   | Minimum order book depth required                  |
| `require_momentum`      | true/false | Must see momentum over lookback period             |
| `lookback_seconds`      | seconds    | Period for momentum confirmation                   |
| `min_seconds_to_expiry` | seconds    | Don't enter if market expires soon                 |

### Exit Rules

| Parameter                 | Meaning                                            |
| ------------------------- | -------------------------------------------------- |
| `profit_target`           | Price to take full profit                          |
| `stop_loss`               | Price to cut losses                                |
| `time_based_exit_seconds` | Force exit after X seconds regardless              |
| `trailing_stop_pct`       | Trail stop by this % as price rises (0 = disabled) |
| `partial_profit_levels`   | List of (price, percent) to exit at                |

### Position Sizing

| Parameter             | Meaning                                        |
| --------------------- | ---------------------------------------------- |
| `base_size`           | Default position size in shares                |
| `max_position_usd`    | Maximum USD risk per trade                     |
| `kelly_fraction`      | Kelly criterion fraction (0.25 = conservative) |
| `win_rate_assumption` | Assumed win rate for sizing calculations       |
| `risk_reward_ratio`   | R:R ratio (1.0 = 1:1, 0.5 = 1:2)               |

---

## Integration with Momentum Controller

The flexible profiles can be integrated with your existing `MomentumController`:

```python
from polymarket_bot.momentum_controller import MomentumController
from polymarket_bot.flexible_trader import AVAILABLE_PROFILES

profile = AVAILABLE_PROFILES["conservative"]

# Use profile settings in momentum strategy
momentum = MomentumController(
    settings=settings.momentum_strategy,  # Or pass profile.to_settings()
    db_path="logs/momentum_trades.db",
    is_live=False,
)
```

---

## Example Scenarios

### Scenario 1: Entry Analysis

```
Profile: MOMENTUM
Market Price: 0.85
─────────────────
✓ In price zone (0.80 - 0.90)
✓ Spread ok (0.01 < 0.015 max)
✓ Depth ok ($800 > $750 min)
✓ Momentum confirmed (30s trend)
✓ Time ok (60s > 45s min)
→ ENTRY ALLOWED, place BUY order at 0.85
```

### Scenario 2: Stop Out

```
Entry Price: 0.85
Target Buy Price: 0.88
Actual Price: 0.76
─────────────────
0.76 < 0.78 (stop loss)
→ HIT STOP LOSS, place SELL at 0.76
→ Loss: (0.76 - 0.85) × 100 shares = -$900
```

### Scenario 3: Profit Target

```
Entry: 0.85
Partial Exit 1: 0.92 (exit 30%)
    Profit: (0.92 - 0.85) × 30 = $2.10
Partial Exit 2: 0.95 (exit 70%)
    Profit: (0.95 - 0.85) × 70 = $7.00
─────────────────
Total Profit: $9.10
```

---

## Next Steps

1. **Test Each Profile** in paper mode

   ```powershell
   python scripts/run_flexible_trader.py --profile conservative
   python scripts/run_flexible_trader.py --profile aggressive
   ```

2. **Monitor Backtest Results** from `logs/momentum_trades.db`

3. **Customize for Your Edge** based on your market observations

4. **Switch to Live** when confident
   ```powershell
   python scripts/run_flexible_trader.py --profile conservative --live
   ```

---

## Files

- `src/polymarket_bot/flexible_trader.py` - Core profiles and configuration
- `scripts/run_flexible_trader.py` - CLI runner with analysis
- `logs/momentum_trades.db` - Trade history and backtest results

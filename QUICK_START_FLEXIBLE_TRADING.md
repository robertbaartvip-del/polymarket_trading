# Quick Start: Flexible BTC 5-Minute Trading

## 📊 What You Now Have

A complete **flexible trading framework** for Polymarket BTC 5-minute markets with:

✅ **5 Pre-Built Trading Profiles** - Ready to use  
✅ **Dynamic Strategy Selection** - Switch based on market conditions  
✅ **Easy Customization** - Create your own profiles  
✅ **Deep Integration** - Works with your existing momentum system  
✅ **Full Analytics** - Entry validation, position sizing, exit planning

---

## 🚀 Get Started in 30 Seconds

### Run with Default Profile (Momentum)

```powershell
python scripts/run_flexible_trader.py
```

### Try Different Profiles

```powershell
python scripts/run_flexible_trader.py --profile momentum
python scripts/run_flexible_trader.py --profile scalp
python scripts/run_flexible_trader.py --profile conservative
python scripts/run_flexible_trader.py --profile aggressive
python scripts/run_flexible_trader.py --profile contrarian
```

### View All Profiles

```powershell
python scripts/run_flexible_trader.py --list
```

---

## 📋 Profile Comparison

| Profile          | Best For                   | Entry     | Exit | Position | Risk         |
| ---------------- | -------------------------- | --------- | ---- | -------- | ------------ |
| **Momentum**     | Trending markets           | 0.80-0.90 | 0.95 | 100 sh   | Moderate     |
| **Contrarian**   | Range-bound trade          | 0.50-0.52 | 0.90 | 75 sh    | Moderate     |
| **Scalp**        | Micro-moves, tight spreads | 0.85-0.90 | 0.88 | 200 sh   | Conservative |
| **Conservative** | Low drawdown, beginners    | 0.82-0.88 | 0.92 | 50 sh    | Conservative |
| **Aggressive**   | Growth seeking             | 0.75-0.95 | 1.00 | 300 sh   | Aggressive   |

---

## 🎯 Common Use Cases

### Scenario 1: Market is Choppy & Wide

```powershell
# Spreads are wide, use conservative low-risk profile
python scripts/run_flexible_trader.py --profile conservative --risk conservative
```

- Smaller position: 50 shares
- Wider margins: 0.82 - 0.88 entry
- Lower target: 0.92

### Scenario 2: Tight Spreads & Liquid

```powershell
# Perfect conditions for scalping
python scripts/run_flexible_trader.py --profile scalp
```

- Higher frequency: 60 second exits
- Quick targets: 0.88 (2-3% move)
- Large position: 200 shares

### Scenario 3: Strong Momentum Visible

```powershell
# Trend is clear, use momentum profile
python scripts/run_flexible_trader.py --profile momentum --risk aggressive
```

- Follow the trend
- Take full target: 0.95 first exit
- Partial profits: 0.92 (30%), 0.95 (70%)

---

## ⚙️ Customize a Profile

### In Code (simple way)

```python
from polymarket_bot.flexible_trader import TradeProfile, AVAILABLE_PROFILES

# Get existing profile
my_profile = AVAILABLE_PROFILES["momentum"]

# Modify it
my_profile.entry_rules.price_threshold_min = 0.78
my_profile.exit_rules.profit_target = 0.96
my_profile.position_sizing.base_size = 150

# Add to registry
AVAILABLE_PROFILES["my_custom"] = my_profile
```

### Run Custom Profile

```powershell
python scripts/run_flexible_trader.py --profile my_custom
```

---

## 🔄 Integration with Your Bot

The flexible profiles integrate seamlessly with your `MomentumController`:

```python
from polymarket_bot.flexible_trader import AVAILABLE_PROFILES
from polymarket_bot.momentum_controller import MomentumController
from dataclasses import replace

# Select profile
profile = AVAILABLE_PROFILES["conservative"]

# Convert to momentum settings
settings_modified = replace(
    base_settings,
    entry_range_min=profile.entry_rules.price_threshold_min,
    entry_range_max=profile.entry_rules.price_threshold_max,
    # ... other fields
)

# Use with your controller
momentum = MomentumController(
    settings=settings_modified,
    db_path="logs/momentum_trades.db",
    is_live=False,
)
```

**See**: `scripts/profile_integration_example.py` for full example

---

## 📈 What Each Section Means

### Entry Rules

- **Price Range**: Don't trade outside this zone
- **Min Imbalance**: Order book must be tilted this much
- **Max Spread**: Don't trade if bid-ask is wider
- **Min Depth**: Book must have this much total liquidity
- **Require Momentum**: Must see price trending right direction

### Exit Rules

- **Profit Target**: Price to exit at full profit
- **Stop Loss**: Price to cut losses
- **Time Exit**: Forced exit if this many seconds pass
- **Partial Levels**: Exit percentages at intermediate prices

### Position Sizing

- **Base Size**: Shares per trade
- **Max Risk**: Dollar limit per position
- **Kelly Fraction**: Position sizing aggressiveness

---

## 🧪 Testing & Backtesting

### Paper Trading (Safe)

```powershell
python scripts/run_flexible_trader.py --profile conservative  # Default is paper
```

### View Analysis Without Trading

```powershell
python scripts/run_flexible_trader.py --profile aggressive --list
```

### Review Trade History

```powershell
python scripts/show_best_bid.py  # Current market state
```

---

## ⚡ Advanced: Create From Scratch

```python
from polymarket_bot.flexible_trader import (
    TradeProfile, TradeMode, RiskLevel,
    EntryRules, ExitRules, PositionSizing, AVAILABLE_PROFILES
)

# Define rules
entry = EntryRules(
    price_threshold_min=0.80,
    price_threshold_max=0.90,
    min_imbalance=0.15,
    max_spread=0.015,
)

exit = ExitRules(
    profit_target=0.95,
    stop_loss=0.78,
    time_based_exit_seconds=120,
)

sizing = PositionSizing(
    base_size=100,
    max_position_usd=500,
)

# Create profile
profile = TradeProfile(
    name="my_edge",
    mode=TradeMode.MOMENTUM,
    risk_level=RiskLevel.MODERATE,
    description="My custom edge",
    entry_rules=entry,
    exit_rules=exit,
    position_sizing=sizing,
)

# Add to registry
AVAILABLE_PROFILES["my_edge"] = profile

# Run it
# python scripts/run_flexible_trader.py --profile my_edge
```

---

## 📚 Files Reference

| File                                     | Purpose                |
| ---------------------------------------- | ---------------------- |
| `src/polymarket_bot/flexible_trader.py`  | Core profiles + config |
| `scripts/run_flexible_trader.py`         | CLI to run profiles    |
| `scripts/profile_integration_example.py` | Integration examples   |
| `scripts/show_best_bid.py`               | Real-time market view  |
| `FLEXIBLE_TRADING_GUIDE.md`              | Detailed documentation |

---

## 🎓 Learning Path

1. **Start Here**:

   ```powershell
   python scripts/run_flexible_trader.py --list
   ```

2. **Try Profiles**:

   ```powershell
   python scripts/run_flexible_trader.py --profile conservative
   python scripts/run_flexible_trader.py --profile aggressive
   ```

3. **Understand the Code**:
   - Read `flexible_trader.py` for profile definitions
   - Check `run_flexible_trader.py` for implementation
4. **Customize**:
   - Modify existing profiles in `flexible_trader.py`
   - Create new profiles for your strategy
5. **Integrate**:
   - Use `profile_integration_example.py` as template
   - Apply profiles to your `MomentumController`

6. **Trade Live**:
   ```powershell
   python scripts/run_flexible_trader.py --profile conservative --live
   ```

---

## 🚨 Important Notes

- **Paper Mode is Default** - All scripts run in paper/simulation mode
- **No Real Money** - Until you explicitly run with `--live` flag
- **.env Settings** - Make sure `.env` is configured first
- **Credentials** - Need API credentials for live trading (in `.env`)

---

## 🔗 Related Scripts

```powershell
# Show live best bid/ask
python scripts/show_best_bid.py

# Integration examples
python scripts/profile_integration_example.py

# Run full momentum bot
python src/polymarket_bot/main.py                    # Contrarian (default)
# (with MOMENTUM_STRATEGY=enabled in .env)          # Momentum mode
```

---

## 📞 Troubleshooting

**Q: "Unknown profile" error**

```powershell
# List available profiles
python scripts/run_flexible_trader.py --list
```

**Q: API connection errors**

- Check `.env` credentials
- Verify internet connection
- Confirm API URLs are accessible

**Q: Market expired before entry**

- Increase `min_seconds_to_expiry` in profile entry rules
- Or reduce time to enter (faster decision making)

**Q: Position too small**

- Increase `base_size` in `position_sizing`
- Increase `max_position_usd` risk limit
- Use aggressive profile instead

**Q: Stops getting hit frequently**

- Reduce `min_imbalance` requirement
- Widen stop loss range with contrarian profile
- Switch to conservative profile with wider exits

---

## ✅ Next Steps

1. **Test all profiles**:

   ```powershell
   foreach ($p in @("momentum","contrarian","scalp","conservative","aggressive")) {
     python scripts/run_flexible_trader.py --profile $p
   }
   ```

2. **Review market conditions** with `show_best_bid.py`

3. **Pick your strategy** based on your risk tolerance

4. **Go live** when confident:
   ```powershell
   python scripts/run_flexible_trader.py --profile conservative --live
   ```

Happy trading! 🚀

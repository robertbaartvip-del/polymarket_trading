# Polymarket BTC 5-Minute Contrarian Bot

Production-oriented Python 3.11 trading bot for Polymarket BTC 5-minute prediction markets.

The bot is built around a selective contrarian rule set:

- trade only BTC 5-minute markets discovered from the Gamma API
- fade emotional overreaction only after the BTC impulse has already started to slow
- require a minimum dwell time after the local BTC peak or trough before entry is allowed
- avoid the noisy 0.48 to 0.52 middle unless the edge is exceptional
- prefer passive limit orders and quick exits
- skip trades where expected edge does not clear spread, fees, and slippage

The default mode is `paper` to keep order placement safe until credentials, allowances, and live execution settings are in place.

Recent production-hardening changes in this project include:

- geoblock-aware pre-trade gating using `GET /api/geoblock`
- market WebSocket freshness checks before entry
- spread, top-of-book depth, imbalance, slippage, and midpoint-drift entry filters
- GTD/FAK order-type support in the execution intent model
- stale working-order cancellation and passive cancel/replace logic
- richer fill accounting for filled size, maker/taker attribution, fees, and rebates
- snapshot journaling around trade decisions for replay/debugging

## Project Structure

```text
.
|-- .env.example
|-- README.md
|-- requirements.txt
|-- src/
|   `-- polymarket_bot/
|       |-- __init__.py
|       |-- config.py
|       |-- exceptions.py
|       |-- execution.py
|       |-- http.py
|       |-- logger.py
|       |-- main.py
|       |-- market_discovery.py
|       |-- models.py
|       |-- orderbook.py
|       |-- risk.py
|       |-- strategy.py
|       `-- clients/
|           |-- __init__.py
|           `-- spot_coinbase.py
`-- tests/
    |-- test_risk.py
    `-- test_strategy.py
```

## Requirements

- Python 3.11
- Polymarket account and Polygon-ready wallet for live trading
- USDC.e balance and approvals if using live execution

## Setup

1. Create a Python 3.11 virtual environment.

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
```

2. Install dependencies.

```powershell
pip install -r requirements.txt
```

3. Copy the environment template and configure it.

```powershell
Copy-Item .env.example .env
```

4. Start in paper mode first.

```dotenv
POLY_TRADING_MODE=paper
```

## Live Trading Notes

For live execution you need:

- `POLY_PRIVATE_KEY`
- `POLY_FUNDER`
- `POLY_SIGNATURE_TYPE`

Optional:

- `POLY_API_KEY`
- `POLY_API_SECRET`
- `POLY_API_PASSPHRASE`

If API credentials are not supplied, the bot derives them through the Polymarket CLOB client using the configured private key.

Additional live execution settings now supported:

- `PASSIVE_ORDER_TYPE` default `GTD`
- `AGGRESSIVE_ORDER_TYPE` default `FAK`
- `PASSIVE_ORDER_TTL_SECONDS`
- `STALE_ORDER_SECONDS`
- `CANCEL_REPLACE_COOLDOWN_SECONDS`

Additional production safety settings now supported:

- `ENABLE_GEOBLOCK_CHECK`
- `MIN_SECONDS_TO_EXPIRY`
- `MAX_SPREAD`
- `MIN_TOP_BOOK_DEPTH`
- `MAX_TOP_BOOK_IMBALANCE`
- `MAX_SLIPPAGE_BPS`
- `MAX_MIDPOINT_DRIFT_BPS`
- `MAX_BOOK_STALENESS_SECONDS`
- `MAX_CLOCK_SKEW_SECONDS`
- `MAX_ACK_LATENCY_MS`
- `MAX_CANCEL_LATENCY_MS`
- `MAX_POSITION_PER_MARKET`
- `MAX_EXPOSURE_PER_SIDE_USD`
- `MIN_SIGNAL_CONFIDENCE`

Important operational requirements:

- ensure your Polymarket wallet is properly funded
- ensure USDC.e and conditional token allowances are set
- verify the chosen signature type and funder address match your account setup
- confirm you are allowed to access Polymarket from your jurisdiction

Important client limitation:

- the current `py-clob-client` version used by this project exposes `GTC`, `GTD`, `FAK`, and `FOK`, but does not expose a dedicated server-side `post_only` flag on `post_order`
- this bot therefore enforces passive-entry behavior locally by pricing non-crossing orders and cancel/replacing when the book moves, but it cannot guarantee exchange-side post-only rejection semantics until the client or a direct API wrapper adds that support

## Run

```powershell
$env:PYTHONPATH = "src"
python -m polymarket_bot.main
```

## Momentum Strategy Workflow

### 1. Configure

Edit `.env` and ensure momentum strategy settings are as desired:

```env
STRATEGY_ENABLED=true
ENTRY_THRESHOLD=0.85
TARGET_EXIT_THRESHOLD=0.95
STOP_LOSS_THRESHOLD=0.78
MOMENTUM_MAX_SPREAD=0.03
# ... other settings
```

### 2. Run Paper Mode (Recommended First)

```bash
# Set trading mode to paper (default)
$env:POLY_TRADING_MODE = "paper"

# Start the main bot (logs to logs/ directory)
$env:PYTHONPATH = "src"
python -m polymarket_bot.main

# In another terminal, start the web dashboard
$env:PYTHONPATH = "src"
uvicorn polymarket_bot.web.app:app --reload
```

Then visit http://localhost:8000 and monitor the "Momentum Strategy" panel.

### 3. Analyze Trades

```bash
# View recent trades
curl http://localhost:8000/api/v1/strategy/trades?limit=50

# Get performance summary
curl http://localhost:8000/api/v1/strategy/performance

# Run backtest
python scripts/backtest_momentum.py --db logs/momentum_trades.db --pretty
```

### 4. Go Live (Advanced)

Once you're confident in paper results:

```env
POLY_TRADING_MODE=live
POLY_PRIVATE_KEY=<your_private_key>
POLY_FUNDER=<your_funder_address>
POLY_SIGNATURE_TYPE=2
```

Start with small position sizes and monitor closely.

## Run

The project also includes a browser-based simulation frontend that uses the same live market discovery, strategy, paper order matching, and risk flow as the bot. The difference is that the bankroll is virtual and provided by you at session start.

If you set `TARGET_MARKET_URL` or `TARGET_MARKET_SLUG`, it can be any recent BTC 5-minute event URL such as `btc-updown-5m-1773847800`. The bot strips the trailing epoch-style suffix, follows that rolling market family, and automatically moves to the next 5-minute contract as Polymarket advances by 300 seconds.

Start the simulator server:

```powershell
$env:PYTHONPATH = "src"
uvicorn polymarket_bot.web.app:app --reload
```

Then open:

```text
http://127.0.0.1:8000
```

The simulator UI lets you:

- enter virtual starting capital
- start and stop a simulation session
- view balance, equity, realized PnL, unrealized PnL, trade count, and win rate
- watch an equity curve that updates from the simulator session state
- inspect recent closed trades with setup, entry, exit, and PnL
- see the current tracked market and the bot's latest action or skip reason
- inspect recent simulated events and trades

## Strategy Summary

### Original Contrarian Strategy

The bot looks for three families of setups:

- overreaction spike: BTC pumps first, then loses momentum, while UP still stays stretched, then buy DOWN
- panic flush: BTC dumps first, then selling slows, while DOWN still stays stretched, then buy UP
- lagged drift: Polymarket continues moving after spot has already stalled, then fade the old direction

The strategy will skip a round when:

- the market is near the 0.48 to 0.52 middle
- the BTC move is still extending without slowdown confirmation
- the peak or trough happened too recently and the impulse has not had time to stall
- the order book is too thin
- expected edge is below spread plus fee plus slippage
- risk limits are hit

The journal also records dangerous continuation skips so you can later train filters on cases where fading would have been too early.

### New: Momentum/Continuation Strategy (0.85 → 0.95)

A production-grade momentum strategy has been added to complement the contrarian approach.

**Entry Logic (Executable Price Required)**

- Entry is allowed **only** when the executable best ask for YES or NO is ≤ 0.85
- All entry decisions use **live orderbook state**, not screen prices or midpoints
- Additional guards must pass:
  - Maximum spread: `MAX_SPREAD` (default 0.03)
  - Minimum time to expiry: `MIN_ENTRY_SECONDS_TO_EXPIRY` (default 75s)
  - Minimum liquidity (top 3 levels): `MIN_DEPTH_TOP3_USD` (default $50)
  - Max book staleness: `MAX_BOOK_STALENESS_MS` (default 2500ms)
  - If enabled, Chainlink/Price-to-Beat alignment checks

**Exit Logic (Executable Price Required)**

- **Take Profit**: best bid of held side ≥ `TARGET_EXIT_THRESHOLD` (default 0.95)
- **Hard Stop Loss**: best bid of held side ≤ `STOP_LOSS_THRESHOLD` (default 0.78)
- **Forced Exit**: when seconds to expiry ≤ `FORCED_EXIT_SECONDS` (default 30s)
- Exits **always use executable best bid**, not midpoint or last trade price

**Position Sizing**

- Limited to `MAX_POSITION_USD` (default $25)
- Configurable via `BANKROLL_USD` and risk per trade

**Cooldowns**

- Post-exit cooldown: `POST_EXIT_COOLDOWN_SEC` (20s default)
- Post-loss cooldown (longer): `POST_LOSS_COOLDOWN_SEC` (45s default)

**Configuration**
All momentum strategy settings are in `.env`, prefixed with `STRATEGY_` or `MOMENTUM_`:

- `STRATEGY_ENABLED` (default true)
- `ENTRY_THRESHOLD` (0.85)
- `TARGET_EXIT_THRESHOLD` (0.95)
- `STOP_LOSS_THRESHOLD` (0.78)
- `MOMENTUM_MAX_SPREAD` (0.03)
- `MIN_ENTRY_SECONDS_TO_EXPIRY` (75)
- `FORCED_EXIT_SECONDS` (30)
- `MAX_POSITION_USD` (25)
- `REQUIRE_CHAINLINK_ALIGNMENT` (true)
- `USE_PRICE_TO_BEAT_FILTER` (true)
- Many more in `.env.example`

**Backtest & Analysis**

```bash
# Run backtest on stored trades
python scripts/backtest_momentum.py --db logs/momentum_trades.db --pretty

# Get overall performance metrics
curl http://localhost:8000/api/v1/strategy/performance

# Get configuration
curl http://localhost:8000/api/v1/strategy/config

# Run backtest for specific market
curl http://localhost:8000/api/v1/backtest/run?market_id=<id>
```

**Key Backtest Metric**
The most important output is **success_rate_85_to_95_before_forced_exit**, which answers:

> Of all executable entries at ≤ 0.85, what percentage reached an executable exit ≥ 0.95 before the forced exit time?

**Important Notes**

- All entry/exit prices use **executable** orderbook prices (best ask for entry, best bid for exit)
- No hidden midpoint or "model price" logic—purely orderbook-driven
- Paper mode is default; no live trading without explicit `.env` configuration
- Momentum trades are persisted in `logs/momentum_trades.db` for replay and analysis

## WebSocket Support

The project includes WebSocket support for Polymarket market updates via:

- `wss://ws-subscriptions-clob.polymarket.com/ws/market`

The main loop now treats stale market WebSocket state as an infrastructure degradation signal and can block new entries when the feed stops updating.

User-order state is still synchronized through the execution client rather than a dedicated authenticated user WebSocket consumer. That is the next gap to close if you want a stricter production architecture.

## Logging

The bot writes:

- standard application logs to the configured log directory
- structured JSONL journal entries for signals, orders, fills, skips, market snapshots, and closed trades
- replayable append-only records through `TradeJournal.replay()`

## Tests

```powershell
$env:PYTHONPATH = "src"
pytest
```

## Safety

- default mode is paper
- all secrets come from environment variables
- retries, timeouts, and explicit error handling are built into network clients
- risk limits include max daily loss, consecutive-loss stop, per-market notional caps, and per-side exposure caps
- infrastructure degradation can trigger a kill switch before new orders are sent
- stale working orders are cancelled automatically and passive entries can be repriced through cancel/replace

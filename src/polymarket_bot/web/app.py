from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from ..config import load_settings
from ..logger import TradeJournal, configure_logging
from ..simulator import SimulatorManager


BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"

settings = load_settings()
logger = configure_logging(settings.logging.log_dir, settings.logging.level)
journal = TradeJournal(settings.logging.log_dir)
manager = SimulatorManager(settings, journal)

app = FastAPI(title="Polymarket BTC 5-Minute Simulator")
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


class StartSimulationRequest(BaseModel):
    virtual_bankroll: float = Field(gt=0, description="Virtual bankroll to simulate with")


@app.on_event("shutdown")
async def _shutdown() -> None:
    await manager.close()


@app.get("/")
async def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/simulator/state")
async def simulator_state() -> dict:
    return await manager.state()


@app.post("/api/simulator/start")
async def simulator_start(request: StartSimulationRequest) -> dict:
    if request.virtual_bankroll < settings.risk.min_notional_usd:
        raise HTTPException(
            status_code=400,
            detail=f"Virtual bankroll must be at least {settings.risk.min_notional_usd:.2f}",
        )
    logger.info("starting simulator bankroll=%.2f", request.virtual_bankroll)
    return await manager.start(request.virtual_bankroll)


@app.post("/api/simulator/stop")
async def simulator_stop() -> dict:
    logger.info("stopping simulator")
    return await manager.stop()


# ============================================================================
# MOMENTUM STRATEGY API ENDPOINTS
# ============================================================================


@app.get("/api/v1/strategy/config")
async def momentum_strategy_config() -> dict:
    """Get momentum strategy configuration."""
    cfg = settings.momentum_strategy
    return {
        "enabled": cfg.enabled,
        "entry_threshold": cfg.entry_threshold,
        "target_exit_threshold": cfg.target_exit_threshold,
        "stop_loss_threshold": cfg.stop_loss_threshold,
        "max_spread": cfg.max_spread,
        "min_entry_seconds_to_expiry": cfg.min_entry_seconds_to_expiry,
        "forced_exit_seconds": cfg.forced_exit_seconds,
        "post_exit_cooldown_sec": cfg.post_exit_cooldown_sec,
        "post_loss_cooldown_sec": cfg.post_loss_cooldown_sec,
        "max_position_usd": cfg.max_position_usd,
        "require_chainlink_alignment": cfg.require_chainlink_alignment,
        "chainlink_alignment_max_diff_bps": cfg.chainlink_alignment_max_diff_bps,
        "use_price_to_beat_filter": cfg.use_price_to_beat_filter,
        "price_to_beat_max_diff_bps": cfg.price_to_beat_max_diff_bps,
        "min_book_freshness_ms": cfg.min_book_freshness_ms,
        "max_book_staleness_ms": cfg.max_book_staleness_ms,
        "min_depth_top3_usd": cfg.min_depth_top3_usd,
        "min_imbalance_for_entry": cfg.min_imbalance_for_entry,
    }


@app.get("/api/v1/strategy/performance")
async def momentum_strategy_performance() -> dict:
    """Get momentum strategy performance summary from repository."""
    from ..momentum_repository import MomentumTradeRepository
    
    repo = MomentumTradeRepository(f"{settings.logging.log_dir}/momentum_trades.db")
    return repo.get_performance_summary()


@app.get("/api/v1/strategy/trades")
async def momentum_strategy_trades(limit: int = 100) -> dict:
    """Get recent completed momentum trades."""
    from ..momentum_repository import MomentumTradeRepository
    
    repo = MomentumTradeRepository(f"{settings.logging.log_dir}/momentum_trades.db")
    trades = repo.get_recent_trades(limit=limit)
    
    return {
        "trades": [
            {
                "trade_id": t.trade_id,
                "market_id": t.market_id,
                "side": t.side,
                "size": t.size,
                "entry_price": t.entry_executable_price,
                "exit_price": t.exit_executable_price,
                "entry_time": t.entry_timestamp.isoformat(),
                "exit_time": t.exit_timestamp.isoformat() if t.exit_timestamp else None,
                "exit_reason": t.exit_reason,
                "realized_pnl": t.realized_pnl_usd,
                "target_hit": t.target_hit,
                "stop_loss_hit": t.stop_loss_hit,
                "forced_exit": t.forced_exit,
            }
            for t in trades
        ],
        "count": len(trades),
    }


@app.post("/api/v1/backtest/run")
async def backtest_strategy(market_id: str | None = None) -> dict:
    """Run backtest on momentum strategy trades."""
    from ..momentum_repository import MomentumTradeRepository
    from ..backtest_service import BacktestService
    
    repo = MomentumTradeRepository(f"{settings.logging.log_dir}/momentum_trades.db")
    service = BacktestService(repo)
    
    if market_id:
        trades = repo.get_trades_for_market(market_id)
    else:
        trades = None
    
    results = service.run_strategy_backtest(trades)
    results["market_id"] = market_id
    return results
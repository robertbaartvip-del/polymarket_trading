from polymarket_bot.config import RiskSettings
from polymarket_bot.models import InfrastructureStatus
from polymarket_bot.risk import RiskManager


def test_position_size_respects_min_order_size() -> None:
    manager = RiskManager(
        RiskSettings(
            bankroll_usd=1000.0,
            risk_per_trade_pct=0.01,
            max_daily_loss_pct=0.03,
            stop_after_consecutive_losses=3,
            max_open_positions=1,
            min_notional_usd=5.0,
            max_notional_usd=50.0,
        )
    )
    size = manager.position_size(entry_price=0.5, tick_size=0.01, min_order_size=5.0)
    assert size >= 5.0


def test_risk_blocks_after_consecutive_losses() -> None:
    manager = RiskManager(
        RiskSettings(
            bankroll_usd=1000.0,
            risk_per_trade_pct=0.01,
            max_daily_loss_pct=0.03,
            stop_after_consecutive_losses=3,
            max_open_positions=1,
            min_notional_usd=5.0,
            max_notional_usd=50.0,
        )
    )
    manager.record_closed_trade(-5.0)
    manager.record_closed_trade(-5.0)
    manager.record_closed_trade(-5.0)
    snapshot = manager.can_trade(open_positions=0)
    assert snapshot.blocked is True
    assert snapshot.reason == "consecutive_losses"


def test_risk_kill_switch_blocks_when_infrastructure_degraded() -> None:
    manager = RiskManager(
        RiskSettings(
            bankroll_usd=1000.0,
            risk_per_trade_pct=0.01,
            max_daily_loss_pct=0.03,
            stop_after_consecutive_losses=3,
            max_open_positions=1,
            min_notional_usd=5.0,
            max_notional_usd=50.0,
        )
    )
    snapshot = manager.assess_entry(
        market_id="market-1",
        side="UP",
        size=10.0,
        entry_price=0.6,
        open_position=None,
        infrastructure=InfrastructureStatus(
            geoblock_ok=True,
            market_ws_healthy=False,
            clock_skew_seconds=9.0,
            book_staleness_seconds=9.0,
            ack_latency_ms=2000.0,
            cancel_latency_ms=None,
            exchange_state_aligned=False,
            reasons=("market_ws_stale",),
        ),
    )
    assert snapshot.blocked is True
    assert snapshot.reason == "infra_kill_switch"

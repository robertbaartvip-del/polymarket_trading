from datetime import datetime, timedelta, timezone
from dataclasses import replace

import pytest

from polymarket_bot.config import load_settings
from polymarket_bot.exceptions import DiscoveryError
from polymarket_bot.logger import TradeJournal
from polymarket_bot.market_discovery import should_refresh_market
from polymarket_bot.models import DiscoveredMarket
from polymarket_bot.simulator import SimulatorManager


def test_simulator_manager_empty_state(tmp_path) -> None:
    journal = TradeJournal(str(tmp_path))
    settings = load_settings()
    manager = SimulatorManager(settings, journal)

    import asyncio

    if hasattr(asyncio, "WindowsSelectorEventLoopPolicy"):
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

    async def _exercise_manager() -> dict:
        try:
            return await manager.state()
        finally:
            await manager.close()

    state = asyncio.run(_exercise_manager())
    assert state["running"] is False
    assert state["virtual_bankroll"] == 0.0


def test_simulator_handles_missing_market_without_crashing(tmp_path, monkeypatch) -> None:
    journal = TradeJournal(str(tmp_path))
    settings = replace(load_settings(), loop_interval_seconds=0.01)
    manager = SimulatorManager(settings, journal)

    async def _raise_discovery_error(self):
        raise DiscoveryError("Could not find an active BTC 5-minute Polymarket market")

    monkeypatch.setattr(
        "polymarket_bot.market_discovery.GammaMarketDiscovery.find_active_btc_market",
        _raise_discovery_error,
    )

    import asyncio

    if hasattr(asyncio, "WindowsSelectorEventLoopPolicy"):
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

    async def _exercise_manager() -> dict:
        try:
            await manager.start(1000.0)
            await asyncio.sleep(0.05)
            state = await manager.state()
            await manager.stop()
            return state
        finally:
            await manager.close()

    state = asyncio.run(_exercise_manager())
    assert state["running"] is True
    assert state["last_action"] == "waiting_for_market"
    assert "Could not find an active BTC 5-minute Polymarket market" in (state["last_error"] or "")


def test_should_refresh_market_when_expiry_is_near() -> None:
    market = DiscoveredMarket(
        market_id="m1",
        condition_id="c1",
        question="Bitcoin Up or Down",
        slug="btc-updown-5m-1",
        start_time=datetime.now(timezone.utc) - timedelta(minutes=4),
        end_time=datetime.now(timezone.utc) + timedelta(seconds=3),
        up_token_id="up",
        down_token_id="down",
        tick_size=0.01,
        min_order_size=5.0,
        neg_risk=False,
        accepting_orders=True,
        raw={},
    )

    assert should_refresh_market(
        market,
        loop_time=10.0,
        last_discovery_monotonic=9.0,
        market_refresh_seconds=20.0,
        loop_interval_seconds=2.0,
    ) is True


def test_should_refresh_market_when_not_accepting_orders() -> None:
    market = DiscoveredMarket(
        market_id="m1",
        condition_id="c1",
        question="Bitcoin Up or Down",
        slug="btc-updown-5m-1",
        start_time=datetime.now(timezone.utc) - timedelta(minutes=1),
        end_time=datetime.now(timezone.utc) + timedelta(minutes=1),
        up_token_id="up",
        down_token_id="down",
        tick_size=0.01,
        min_order_size=5.0,
        neg_risk=False,
        accepting_orders=False,
        raw={},
    )

    assert should_refresh_market(
        market,
        loop_time=10.0,
        last_discovery_monotonic=9.0,
        market_refresh_seconds=20.0,
        loop_interval_seconds=2.0,
    ) is True
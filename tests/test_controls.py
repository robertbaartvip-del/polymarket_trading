from datetime import timedelta

from polymarket_bot.config import ApiSettings, GuardSettings
from polymarket_bot.controls import OperationalGuard
from polymarket_bot.models import InfrastructureStatus, MarketSnapshot, OrderBookLevel, OrderBookSnapshot, TokenMarketState, TradeSignal, DiscoveredMarket, utc_now


def _book(token_id: str, bid: float, ask: float, bid_size: float = 100.0, ask_size: float = 100.0) -> OrderBookSnapshot:
    now = utc_now()
    return OrderBookSnapshot(
        token_id=token_id,
        market_id="market-1",
        timestamp=now,
        bids=[OrderBookLevel(price=bid, size=bid_size)],
        asks=[OrderBookLevel(price=ask, size=ask_size)],
        last_trade_price=(bid + ask) / 2.0,
        tick_size=0.01,
        min_order_size=5.0,
        neg_risk=False,
    )


def _snapshot(bid_size: float = 100.0, ask_size: float = 100.0, ask: float = 0.33) -> MarketSnapshot:
    now = utc_now()
    market = DiscoveredMarket(
        market_id="market-1",
        condition_id="condition-1",
        question="Will Bitcoin be up in 5 minutes?",
        slug="btc-up-5m",
        start_time=now,
        end_time=now + timedelta(minutes=5),
        up_token_id="up-token",
        down_token_id="down-token",
        tick_size=0.01,
        min_order_size=5.0,
        neg_risk=False,
        accepting_orders=True,
        raw={},
    )
    return MarketSnapshot(
        market=market,
        up=TokenMarketState(label="UP", token_id="up-token", book=_book("up-token", 0.67, 0.69), recent_price=0.68, price_timestamp=now),
        down=TokenMarketState(label="DOWN", token_id="down-token", book=_book("down-token", 0.30, ask, bid_size=bid_size, ask_size=ask_size), recent_price=0.31, price_timestamp=now),
        captured_at=now,
    )


def _guard() -> OperationalGuard:
    return OperationalGuard(
        ApiSettings(
            gamma_api_url="https://gamma-api.polymarket.com",
            clob_api_url="https://clob.polymarket.com",
            clob_ws_url="wss://ws-subscriptions-clob.polymarket.com/ws/market",
            spot_rest_url="https://api.exchange.coinbase.com",
            spot_ws_url="wss://ws-feed.exchange.coinbase.com",
            spot_product_id="BTC-USD",
            timeout_seconds=5.0,
            retry_attempts=1,
            retry_backoff_seconds=0.1,
        ),
        GuardSettings(
            enable_geoblock_check=False,
            min_seconds_to_expiry=90,
            max_spread=0.035,
            min_top_book_depth=25.0,
            max_top_book_imbalance=0.9,
            max_slippage_bps=20.0,
            max_midpoint_drift_bps=20.0,
            max_book_staleness_seconds=5.0,
            max_clock_skew_seconds=5.0,
            max_ack_latency_ms=1500.0,
            max_cancel_latency_ms=1500.0,
        ),
    )


def _signal() -> TradeSignal:
    now = utc_now()
    return TradeSignal(
        buy_label="DOWN",
        token_id="down-token",
        setup="overreaction_spike",
        entry_price=0.31,
        target_price=0.36,
        stop_price=0.28,
        expected_edge=0.05,
        estimated_cost=0.01,
        confidence=0.8,
        thesis="fade the stretched UP contract",
        invalidate_on_spot_breakout=True,
        post_only=True,
        expires_at=now + timedelta(seconds=60),
    )


def _infrastructure() -> InfrastructureStatus:
    return InfrastructureStatus(
        geoblock_ok=True,
        market_ws_healthy=True,
        clock_skew_seconds=0.5,
        book_staleness_seconds=0.5,
        ack_latency_ms=50.0,
        cancel_latency_ms=50.0,
        exchange_state_aligned=True,
        reasons=(),
    )


def test_entry_gate_blocks_thin_top_of_book() -> None:
    result = _guard().evaluate_entry(
        _snapshot(bid_size=10.0, ask_size=10.0),
        _signal(),
        size=30.0,
        min_signal_confidence=0.55,
        infrastructure=_infrastructure(),
        has_open_order=False,
    )
    assert result.allowed is False
    assert result.reason == "insufficient_top_depth"


def test_entry_gate_blocks_wide_spread() -> None:
    result = _guard().evaluate_entry(
        _snapshot(ask=0.40),
        _signal(),
        size=10.0,
        min_signal_confidence=0.55,
        infrastructure=_infrastructure(),
        has_open_order=False,
    )
    assert result.allowed is False
    assert result.reason == "spread_too_wide"
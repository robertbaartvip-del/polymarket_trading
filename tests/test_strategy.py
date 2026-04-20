from datetime import timedelta

from polymarket_bot.config import StrategySettings
from polymarket_bot.models import (
    DiscoveredMarket,
    MarketSnapshot,
    OrderBookLevel,
    OrderBookSnapshot,
    SpotTick,
    TokenMarketState,
    utc_now,
)
from polymarket_bot.strategy import ContrarianStrategy


def _book(token_id: str, bid: float, ask: float) -> OrderBookSnapshot:
    now = utc_now()
    return OrderBookSnapshot(
        token_id=token_id,
        market_id="market-1",
        timestamp=now,
        bids=[OrderBookLevel(price=bid, size=100.0)],
        asks=[OrderBookLevel(price=ask, size=100.0)],
        last_trade_price=(bid + ask) / 2.0,
        tick_size=0.01,
        min_order_size=5.0,
        neg_risk=False,
    )


def _spot_ticks(now, prices: list[float], spacing_seconds: int = 2) -> list[SpotTick]:
    return [
        SpotTick(price=price, timestamp=now + timedelta(seconds=index * spacing_seconds))
        for index, price in enumerate(prices)
    ]


def test_strategy_fades_up_overreaction() -> None:
    settings = StrategySettings(
        avoid_zone_low=0.48,
        avoid_zone_high=0.52,
        stretch_threshold=0.62,
        extreme_stretch_threshold=0.70,
        spot_move_threshold_bps=4.0,
        spot_retrace_threshold_bps=2.5,
        weakening_ratio=0.35,
        min_impulse_dwell_seconds=4.0,
        slowdown_body_ratio=0.45,
        dangerous_continuation_bps=2.0,
        expected_edge_buffer=0.0025,
        estimated_maker_fee_bps=0.0,
        estimated_taker_fee_bps=0.0,
        estimated_slippage_bps=8.0,
        min_take_profit=0.03,
        max_take_profit=0.06,
        invalidation_buffer=0.02,
        max_hold_seconds=40,
        post_only_entries=True,
    )
    strategy = ContrarianStrategy(settings)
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
    snapshot = MarketSnapshot(
        market=market,
        up=TokenMarketState(label="UP", token_id="up-token", book=_book("up-token", 0.68, 0.70), recent_price=0.69, price_timestamp=now),
        down=TokenMarketState(label="DOWN", token_id="down-token", book=_book("down-token", 0.30, 0.33), recent_price=0.31, price_timestamp=now),
        captured_at=now,
    )
    spot_samples = _spot_ticks(now, [99950.0, 100040.0, 100060.0, 100055.0, 100030.0])

    signal = strategy.generate_signal(snapshot, spot_samples)
    assert signal is not None
    assert signal.buy_label == "DOWN"


def test_strategy_uses_fixed_limit_entry_and_exit_prices_when_configured() -> None:
    settings = StrategySettings(
        avoid_zone_low=0.48,
        avoid_zone_high=0.52,
        stretch_threshold=0.62,
        extreme_stretch_threshold=0.70,
        spot_move_threshold_bps=4.0,
        spot_retrace_threshold_bps=2.5,
        weakening_ratio=0.35,
        min_impulse_dwell_seconds=4.0,
        slowdown_body_ratio=0.45,
        dangerous_continuation_bps=2.0,
        expected_edge_buffer=0.0025,
        estimated_maker_fee_bps=0.0,
        estimated_taker_fee_bps=0.0,
        estimated_slippage_bps=8.0,
        min_take_profit=0.03,
        max_take_profit=0.06,
        invalidation_buffer=0.02,
        max_hold_seconds=40,
        post_only_entries=True,
        entry_limit_price=0.85,
        exit_limit_price=0.93,
    )
    strategy = ContrarianStrategy(settings)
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
    snapshot = MarketSnapshot(
        market=market,
        up=TokenMarketState(label="UP", token_id="up-token", book=_book("up-token", 0.68, 0.70), recent_price=0.69, price_timestamp=now),
        down=TokenMarketState(label="DOWN", token_id="down-token", book=_book("down-token", 0.30, 0.33), recent_price=0.31, price_timestamp=now),
        captured_at=now,
    )
    spot_samples = _spot_ticks(now, [99950.0, 100040.0, 100060.0, 100055.0, 100030.0])

    signal = strategy.generate_signal(snapshot, spot_samples)
    assert signal is not None
    assert signal.entry_price == 0.85
    assert signal.target_price == 0.93


def test_strategy_skips_immediate_fade_when_pump_keeps_extending() -> None:
    settings = StrategySettings(
        avoid_zone_low=0.48,
        avoid_zone_high=0.52,
        stretch_threshold=0.62,
        extreme_stretch_threshold=0.70,
        spot_move_threshold_bps=4.0,
        spot_retrace_threshold_bps=2.5,
        weakening_ratio=0.35,
        min_impulse_dwell_seconds=4.0,
        slowdown_body_ratio=0.45,
        dangerous_continuation_bps=2.0,
        expected_edge_buffer=0.0025,
        estimated_maker_fee_bps=0.0,
        estimated_taker_fee_bps=0.0,
        estimated_slippage_bps=8.0,
        min_take_profit=0.03,
        max_take_profit=0.06,
        invalidation_buffer=0.02,
        max_hold_seconds=40,
        post_only_entries=True,
    )
    strategy = ContrarianStrategy(settings)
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
    snapshot = MarketSnapshot(
        market=market,
        up=TokenMarketState(label="UP", token_id="up-token", book=_book("up-token", 0.69, 0.71), recent_price=0.70, price_timestamp=now),
        down=TokenMarketState(label="DOWN", token_id="down-token", book=_book("down-token", 0.29, 0.31), recent_price=0.30, price_timestamp=now),
        captured_at=now,
    )
    spot_samples = _spot_ticks(now, [99950.0, 100020.0, 100060.0, 100090.0, 100120.0])

    assert strategy.generate_signal(snapshot, spot_samples) is None


def test_strategy_requires_impulse_dwell_before_fading() -> None:
    settings = StrategySettings(
        avoid_zone_low=0.48,
        avoid_zone_high=0.52,
        stretch_threshold=0.62,
        extreme_stretch_threshold=0.70,
        spot_move_threshold_bps=4.0,
        spot_retrace_threshold_bps=2.5,
        weakening_ratio=0.35,
        min_impulse_dwell_seconds=6.0,
        slowdown_body_ratio=0.45,
        dangerous_continuation_bps=2.0,
        expected_edge_buffer=0.0025,
        estimated_maker_fee_bps=0.0,
        estimated_taker_fee_bps=0.0,
        estimated_slippage_bps=8.0,
        min_take_profit=0.03,
        max_take_profit=0.06,
        invalidation_buffer=0.02,
        max_hold_seconds=40,
        post_only_entries=True,
    )
    strategy = ContrarianStrategy(settings)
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
    snapshot = MarketSnapshot(
        market=market,
        up=TokenMarketState(label="UP", token_id="up-token", book=_book("up-token", 0.68, 0.70), recent_price=0.69, price_timestamp=now),
        down=TokenMarketState(label="DOWN", token_id="down-token", book=_book("down-token", 0.30, 0.33), recent_price=0.31, price_timestamp=now),
        captured_at=now,
    )
    spot_samples = _spot_ticks(now, [99950.0, 100040.0, 100060.0, 100055.0, 100030.0], spacing_seconds=1)

    assert strategy.generate_signal(snapshot, spot_samples) is None


def test_strategy_skips_middle() -> None:
    settings = StrategySettings(
        avoid_zone_low=0.48,
        avoid_zone_high=0.52,
        stretch_threshold=0.62,
        extreme_stretch_threshold=0.70,
        spot_move_threshold_bps=4.0,
        spot_retrace_threshold_bps=2.5,
        weakening_ratio=0.35,
        min_impulse_dwell_seconds=4.0,
        slowdown_body_ratio=0.45,
        dangerous_continuation_bps=2.0,
        expected_edge_buffer=0.0025,
        estimated_maker_fee_bps=0.0,
        estimated_taker_fee_bps=0.0,
        estimated_slippage_bps=8.0,
        min_take_profit=0.03,
        max_take_profit=0.06,
        invalidation_buffer=0.02,
        max_hold_seconds=40,
        post_only_entries=True,
    )
    strategy = ContrarianStrategy(settings)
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
    snapshot = MarketSnapshot(
        market=market,
        up=TokenMarketState(label="UP", token_id="up-token", book=_book("up-token", 0.49, 0.51), recent_price=0.50, price_timestamp=now),
        down=TokenMarketState(label="DOWN", token_id="down-token", book=_book("down-token", 0.49, 0.51), recent_price=0.50, price_timestamp=now),
        captured_at=now,
    )
    spot_samples = _spot_ticks(now, [100000.0, 100001.0, 100002.0, 100001.0, 100000.0])
    assert strategy.generate_signal(snapshot, spot_samples) is None


def test_strategy_can_cover_every_market_when_enabled() -> None:
    settings = StrategySettings(
        avoid_zone_low=0.48,
        avoid_zone_high=0.52,
        stretch_threshold=0.62,
        extreme_stretch_threshold=0.70,
        spot_move_threshold_bps=4.0,
        spot_retrace_threshold_bps=2.5,
        weakening_ratio=0.35,
        min_impulse_dwell_seconds=4.0,
        slowdown_body_ratio=0.45,
        dangerous_continuation_bps=2.0,
        expected_edge_buffer=0.0025,
        estimated_maker_fee_bps=0.0,
        estimated_taker_fee_bps=0.0,
        estimated_slippage_bps=8.0,
        min_take_profit=0.03,
        max_take_profit=0.06,
        invalidation_buffer=0.02,
        max_hold_seconds=40,
        post_only_entries=True,
        entry_limit_price=0.85,
        exit_limit_price=0.93,
        trade_every_market=True,
    )
    strategy = ContrarianStrategy(settings)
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
    snapshot = MarketSnapshot(
        market=market,
        up=TokenMarketState(label="UP", token_id="up-token", book=_book("up-token", 0.49, 0.51), recent_price=0.50, price_timestamp=now),
        down=TokenMarketState(label="DOWN", token_id="down-token", book=_book("down-token", 0.49, 0.51), recent_price=0.50, price_timestamp=now),
        captured_at=now,
    )
    spot_samples = _spot_ticks(now, [100000.0, 100001.0, 100002.0, 100001.0, 100000.0])

    signal = strategy.generate_signal(snapshot, spot_samples)
    assert signal is not None
    assert signal.setup == "market_coverage"
    assert signal.entry_price == 0.85
    assert signal.target_price == 0.93
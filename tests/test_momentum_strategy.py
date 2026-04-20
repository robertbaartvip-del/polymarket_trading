"""
Tests for momentum strategy.
"""
import pytest
from datetime import datetime, timezone

from src.polymarket_bot.config import MomentumStrategySettings
from src.polymarket_bot.feature_engine import FeatureEngine
from src.polymarket_bot.models import (
    BookMetrics,
    DiscoveredMarket,
    MarketSnapshot,
    OrderBookLevel,
    OrderBookSnapshot,
    TokenMarketState,
    utc_now,
)
from src.polymarket_bot.momentum_strategy import MomentumStrategyEngine


@pytest.fixture
def momentum_settings():
    return MomentumStrategySettings(
        enabled=True,
        entry_threshold=0.85,
        target_exit_threshold=0.95,
        stop_loss_threshold=0.78,
        max_spread=0.03,
        min_entry_seconds_to_expiry=75,
        forced_exit_seconds=30,
        post_exit_cooldown_sec=20,
        post_loss_cooldown_sec=45,
        max_position_usd=25.0,
        require_chainlink_alignment=False,
        chainlink_alignment_max_diff_bps=20,
        use_price_to_beat_filter=False,
        price_to_beat_max_diff_bps=25,
        min_book_freshness_ms=0,
        max_book_staleness_ms=2500,
        min_depth_top3_usd=50.0,
        min_imbalance_for_entry=0.05,
        enable_event_level_backtest=True,
    )


@pytest.fixture
def momentum_engine(momentum_settings):
    return MomentumStrategyEngine(momentum_settings)


@pytest.fixture
def mock_market_snapshot():
    """Create a mock market snapshot for testing."""
    now = utc_now()
    market = DiscoveredMarket(
        market_id="test_market_123",
        condition_id="test_condition",
        question="Will BTC go up?",
        slug="btc-test",
        start_time=now,
        end_time=now.replace(hour=now.hour + 1),
        up_token_id="token_yes",
        down_token_id="token_no",
        tick_size=0.01,
        min_order_size=5.0,
        neg_risk=False,
        accepting_orders=True,
        raw={},
    )

    # Create order books with good entry conditions
    yes_book = OrderBookSnapshot(
        token_id="token_yes",
        market_id="test_market_123",
        timestamp=now,
        bids=[
            OrderBookLevel(price=0.84, size=100.0),
            OrderBookLevel(price=0.83, size=100.0),
            OrderBookLevel(price=0.82, size=100.0),
        ],
        asks=[
            OrderBookLevel(price=0.85, size=100.0),
            OrderBookLevel(price=0.86, size=100.0),
            OrderBookLevel(price=0.87, size=100.0),
        ],
        last_trade_price=0.845,
        tick_size=0.01,
        min_order_size=5.0,
        neg_risk=False,
    )

    no_book = OrderBookSnapshot(
        token_id="token_no",
        market_id="test_market_123",
        timestamp=now,
        bids=[
            OrderBookLevel(price=0.15, size=100.0),
            OrderBookLevel(price=0.14, size=100.0),
            OrderBookLevel(price=0.13, size=100.0),
        ],
        asks=[
            OrderBookLevel(price=0.16, size=100.0),
            OrderBookLevel(price=0.17, size=100.0),
            OrderBookLevel(price=0.18, size=100.0),
        ],
        last_trade_price=0.155,
        tick_size=0.01,
        min_order_size=5.0,
        neg_risk=False,
    )

    return MarketSnapshot(
        market=market,
        up=TokenMarketState(label="UP", token_id="token_yes", book=yes_book, recent_price=0.845, price_timestamp=now),
        down=TokenMarketState(label="DOWN", token_id="token_no", book=no_book, recent_price=0.155, price_timestamp=now),
        captured_at=now,
    )


def test_entry_only_triggers_on_best_ask_below_threshold(momentum_engine, mock_market_snapshot):
    """Entry should only trigger when best ask <= 0.85."""
    signal = momentum_engine.evaluate_entry_signal(mock_market_snapshot)
    
    # YES side has best ask of 0.85 (eligible)
    assert signal.yes_eligible is True
    
    # NO side has best ask of 0.16 (eligible)
    assert signal.no_eligible is True


def test_entry_blocked_by_high_best_ask(momentum_engine, mock_market_snapshot):
    """Entry should be blocked if best ask > threshold."""
    # Modify YES book to have best ask > 0.85
    too_high_ask = OrderBookSnapshot(
        token_id="token_yes",
        market_id="test_market_123",
        timestamp=mock_market_snapshot.up.book.timestamp,
        bids=mock_market_snapshot.up.book.bids,
        asks=[
            OrderBookLevel(price=0.90, size=100.0),  # Too high
            OrderBookLevel(price=0.91, size=100.0),
            OrderBookLevel(price=0.92, size=100.0),
        ],
        last_trade_price=0.845,
        tick_size=0.01,
        min_order_size=5.0,
        neg_risk=False,
    )
    
    modified_snapshot = MarketSnapshot(
        market=mock_market_snapshot.market,
        up=TokenMarketState(
            label="UP",
            token_id="token_yes",
            book=too_high_ask,
            recent_price=0.845,
            price_timestamp=mock_market_snapshot.up.price_timestamp,
        ),
        down=mock_market_snapshot.down,
        captured_at=mock_market_snapshot.captured_at,
    )
    
    signal = momentum_engine.evaluate_entry_signal(modified_snapshot)
    assert signal.yes_eligible is False
    assert "best_ask" in str(signal.reasons_yes_blocked).lower()


def test_exit_at_target_price(momentum_engine, mock_market_snapshot):
    """Exit should trigger when best bid >= target threshold (0.95)."""
    position = momentum_engine.create_position_from_signal(
        pytest.raises(AttributeError),  # Signal object
        "YES",
        100.0,
        mock_market_snapshot,
    )
    
    # Modify market so best bid reaches target
    target_reached = OrderBookSnapshot(
        token_id="token_yes",
        market_id="test_market_123",
        timestamp=mock_market_snapshot.up.book.timestamp,
        bids=[
            OrderBookLevel(price=0.95, size=100.0),  # At target
            OrderBookLevel(price=0.94, size=100.0),
            OrderBookLevel(price=0.93, size=100.0),
        ],
        asks=mock_market_snapshot.up.book.asks,
        last_trade_price=0.95,
        tick_size=0.01,
        min_order_size=5.0,
        neg_risk=False,
    )
    
    modified_snapshot = MarketSnapshot(
        market=mock_market_snapshot.market,
        up=TokenMarketState(
            label="UP",
            token_id="token_yes",
            book=target_reached,
            recent_price=0.95,
            price_timestamp=mock_market_snapshot.up.price_timestamp,
        ),
        down=mock_market_snapshot.down,
        captured_at=mock_market_snapshot.captured_at,
    )
    
    if position:
        should_exit, reason = momentum_engine.evaluate_exit_signal(position, modified_snapshot)
        assert should_exit is True
        assert reason == "target_hit"


def test_feature_engine_computes_book_metrics():
    """Feature engine should correctly compute order book metrics."""
    engine = FeatureEngine()
    
    now = utc_now()
    book = OrderBookSnapshot(
        token_id="test",
        market_id="test",
        timestamp=now,
        bids=[
            OrderBookLevel(price=0.84, size=100.0),
            OrderBookLevel(price=0.83, size=100.0),
        ],
        asks=[
            OrderBookLevel(price=0.85, size=100.0),
            OrderBookLevel(price=0.86, size=100.0),
        ],
        last_trade_price=0.845,
        tick_size=0.01,
        min_order_size=5.0,
        neg_risk=False,
    )
    
    metrics = engine._compute_book_metrics(book, book, now, 0.0)
    
    assert metrics.best_bid_yes == 0.84
    assert metrics.best_ask_yes == 0.85
    assert metrics.spread_yes == pytest.approx(0.01, abs=0.001)


def test_strategy_honors_spread_limit(momentum_engine, momentum_settings):
    """Entry should be blocked if spread exceeds max_spread."""
    settings = MomentumStrategySettings(
        enabled=True,
        entry_threshold=0.85,
        target_exit_threshold=0.95,
        stop_loss_threshold=0.78,
        max_spread=0.01,  # Very tight spread requirement
        min_entry_seconds_to_expiry=75,
        forced_exit_seconds=30,
        post_exit_cooldown_sec=20,
        post_loss_cooldown_sec=45,
        max_position_usd=25.0,
        require_chainlink_alignment=False,
        chainlink_alignment_max_diff_bps=20,
        use_price_to_beat_filter=False,
        price_to_beat_max_diff_bps=25,
        min_book_freshness_ms=0,
        max_book_staleness_ms=2500,
        min_depth_top3_usd=50.0,
        min_imbalance_for_entry=0.05,
        enable_event_level_backtest=True,
    )
    
    engine = MomentumStrategyEngine(settings)
    
    # Create snapshot with wider spread
    now = utc_now()
    market = DiscoveredMarket(
        market_id="spread_test",
        condition_id="test",
        question="Test",
        slug="test",
        start_time=now,
        end_time=now.replace(hour=now.hour + 1),
        up_token_id="yes",
        down_token_id="no",
        tick_size=0.01,
        min_order_size=5.0,
        neg_risk=False,
        accepting_orders=True,
        raw={},
    )
    
    wide_spread_book = OrderBookSnapshot(
        token_id="yes",
        market_id="spread_test",
        timestamp=now,
        bids=[OrderBookLevel(price=0.80, size=100.0)],
        asks=[OrderBookLevel(price=0.85, size=100.0)],  # Spread of 0.05 > max 0.01
        last_trade_price=0.825,
        tick_size=0.01,
        min_order_size=5.0,
        neg_risk=False,
    )
    
    thin_no_book = OrderBookSnapshot(
        token_id="no",
        market_id="spread_test",
        timestamp=now,
        bids=[OrderBookLevel(price=0.15, size=100.0)],
        asks=[OrderBookLevel(price=0.16, size=100.0)],
        last_trade_price=0.155,
        tick_size=0.01,
        min_order_size=5.0,
        neg_risk=False,
    )
    
    snapshot = MarketSnapshot(
        market=market,
        up=TokenMarketState(label="UP", token_id="yes", book=wide_spread_book, recent_price=0.825, price_timestamp=now),
        down=TokenMarketState(label="DOWN", token_id="no", book=thin_no_book, recent_price=0.155, price_timestamp=now),
        captured_at=now,
    )
    
    signal = engine.evaluate_entry_signal(snapshot)
    
    # YES should be blocked due to wide spread
    assert signal.yes_eligible is False
    # NO should still be eligible
    assert signal.no_eligible is True

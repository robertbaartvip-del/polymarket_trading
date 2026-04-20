"""
Tests for FeatureBuilder (probability strategy feature computation)

Tests the computation of market features from raw data.
"""
from __future__ import annotations

import pytest
from datetime import datetime, timedelta, timezone

from polymarket_bot.feature_engine import FeatureBuilder
from polymarket_bot.models import (
    DiscoveredMarket,
    MarketSnapshot,
    OrderBookLevel,
    OrderBookSnapshot,
    SpotTick,
    TokenMarketState,
)


@pytest.fixture
def feature_builder() -> FeatureBuilder:
    """Create a FeatureBuilder instance."""
    return FeatureBuilder()


@pytest.fixture
def sample_market() -> DiscoveredMarket:
    """Create a sample market."""
    now = datetime.now(timezone.utc)
    end_time = now + timedelta(minutes=5)
    
    return DiscoveredMarket(
        market_id="0x123abc",
        condition_id="0xabc123",
        question="Will BTC be above $50k in 5 minutes?",
        slug="will-btc-be-above-50k-in-5-min",
        start_time=now,
        end_time=end_time,
        up_token_id="0xup",
        down_token_id="0xdown",
        tick_size=0.01,
        min_order_size=1.0,
        neg_risk=False,
        accepting_orders=True,
        raw={},
    )


@pytest.fixture
def sample_orderbook(now: datetime = None) -> OrderBookSnapshot:
    """Create a sample orderbook snapshot."""
    if now is None:
        now = datetime.now(timezone.utc)
    
    return OrderBookSnapshot(
        token_id="0xdown",
        market_id="0x123abc",
        timestamp=now,
        bids=[
            OrderBookLevel(price=0.48, size=100.0),
            OrderBookLevel(price=0.47, size=200.0),
            OrderBookLevel(price=0.46, size=150.0),
        ],
        asks=[
            OrderBookLevel(price=0.50, size=120.0),
            OrderBookLevel(price=0.51, size=180.0),
            OrderBookLevel(price=0.52, size=200.0),
        ],
        last_trade_price=0.49,
        tick_size=0.01,
        min_order_size=1.0,
        neg_risk=False,
    )


@pytest.fixture
def sample_snapshot(sample_market: DiscoveredMarket, sample_orderbook: OrderBookSnapshot) -> MarketSnapshot:
    """Create a sample market snapshot."""
    return MarketSnapshot(
        market=sample_market,
        up=TokenMarketState(
            label="UP",
            token_id="0xup",
            book=sample_orderbook,
            recent_price=0.51,
            price_timestamp=datetime.now(timezone.utc),
        ),
        down=TokenMarketState(
            label="DOWN",
            token_id="0xdown",
            book=sample_orderbook,
            recent_price=0.49,
            price_timestamp=datetime.now(timezone.utc),
        ),
        captured_at=datetime.now(timezone.utc),
    )


@pytest.fixture
def sample_spot_samples() -> list[SpotTick]:
    """Create sample spot price history."""
    now = datetime.now(timezone.utc)
    samples = []
    price = 50000.0
    
    for i in range(20):
        # Simulate small random walk
        import random
        price += random.gauss(0, 20)  # ~20 bps movement per sample
        samples.append(SpotTick(price=price, timestamp=now - timedelta(seconds=20 - i)))
    
    return samples


class TestComputeShortDrift:
    def test_no_samples(self, feature_builder: FeatureBuilder) -> None:
        """Should return 0 with no samples."""
        drift = feature_builder._compute_short_drift([], 50000.0)
        assert drift == 0.0

    def test_single_sample(self, feature_builder: FeatureBuilder) -> None:
        """Should return 0 with single sample."""
        samples = [SpotTick(price=50000.0, timestamp=datetime.now(timezone.utc))]
        drift = feature_builder._compute_short_drift(samples, 50000.0)
        assert drift == 0.0

    def test_upward_drift(self, feature_builder: FeatureBuilder) -> None:
        """Should detect upward drift."""
        now = datetime.now(timezone.utc)
        samples = [
            SpotTick(price=50000.0, timestamp=now - timedelta(seconds=2)),
            SpotTick(price=50100.0, timestamp=now - timedelta(seconds=1)),
            SpotTick(price=50150.0, timestamp=now),
        ]
        drift = feature_builder._compute_short_drift(samples, 50150.0)
        assert drift > 20.0  # More than 20 bps positive

    def test_downward_drift(self, feature_builder: FeatureBuilder) -> None:
        """Should detect downward drift."""
        now = datetime.now(timezone.utc)
        samples = [
            SpotTick(price=50000.0, timestamp=now - timedelta(seconds=2)),
            SpotTick(price=49900.0, timestamp=now - timedelta(seconds=1)),
            SpotTick(price=49850.0, timestamp=now),
        ]
        drift = feature_builder._compute_short_drift(samples, 49850.0)
        assert drift < -20.0  # More than -20 bps


class TestComputeRealizedVol:
    def test_no_samples(self, feature_builder: FeatureBuilder) -> None:
        """Should return 0 with no samples."""
        vol = feature_builder._compute_realized_vol([])
        assert vol == 0.0

    def test_constant_price(self, feature_builder: FeatureBuilder) -> None:
        """Should return near 0 for constant price."""
        now = datetime.now(timezone.utc)
        samples = [
            SpotTick(price=50000.0, timestamp=now - timedelta(seconds=i))
            for i in range(10)
        ]
        vol = feature_builder._compute_realized_vol(samples)
        assert 0.0 <= vol < 10.0  # Very low volatility

    def test_volatile_price(self, feature_builder: FeatureBuilder) -> None:
        """Should detect volatility in price movement."""
        now = datetime.now(timezone.utc)
        prices = [50000.0, 50500.0, 49800.0, 50200.0, 49900.0, 50300.0, 49700.0]
        samples = [
            SpotTick(price=price, timestamp=now - timedelta(seconds=i))
            for i, price in enumerate(prices)
        ]
        vol = feature_builder._compute_realized_vol(samples)
        assert vol > 50.0  # Measurable volatility

    def test_vol_in_range(self, feature_builder: FeatureBuilder) -> None:
        """Realized vol should be capped."""
        now = datetime.now(timezone.utc)
        # Very large moves
        samples = [
            SpotTick(price=50000.0 * (1.5 if i % 2 == 0 else 0.5), timestamp=now - timedelta(seconds=i))
            for i in range(10)
        ]
        vol = feature_builder._compute_realized_vol(samples)
        assert vol <= 5000.0  # Capped at 5000 bps


class TestComputeRemainingVol:
    def test_zero_time(self, feature_builder: FeatureBuilder) -> None:
        """Should return floor (50 bps) if no time remaining."""
        remaining = feature_builder._compute_remaining_vol(200.0, 0.0)
        assert remaining == 50.0

    def test_full_window_time(self, feature_builder: FeatureBuilder) -> None:
        """Should equal realized vol if full window time remaining."""
        remaining = feature_builder._compute_remaining_vol(200.0, 300.0)
        assert 190.0 < remaining < 210.0  # Close to 200

    def test_half_time(self, feature_builder: FeatureBuilder) -> None:
        """Should be sqrt(0.5) times realized vol for half time."""
        realized = 200.0
        remaining = feature_builder._compute_remaining_vol(realized, 150.0)  # Half of 300
        # sqrt(0.5) ≈ 0.707
        expected = realized * 0.707
        assert abs(remaining - expected) < 10.0


class TestComputeFeatures:
    def test_features_shape(
        self,
        feature_builder: FeatureBuilder,
        sample_snapshot: MarketSnapshot,
        sample_spot_samples: list[SpotTick],
    ) -> None:
        """Should compute all required features."""
        features = feature_builder.compute_features(
            snapshot=sample_snapshot,
            spot_samples=sample_spot_samples,
            chainlink_price=50000.0,
            binance_price=50050.0,
        )
        
        assert features.price_to_beat == 0.50
        assert features.seconds_to_expiry > 0
        assert features.chainlink_price == 50000.0
        assert features.binance_price == 50050.0
        assert features.margin_to_beat == 49950.0
        assert features.lead_gap_bps > 0.0  # Binance > Chainlink
        assert features.z_score is not None
        assert features.book_imbalance is not None
        assert features.spread_bps >= 0.0
        assert features.top_depth_usd > 0.0
        assert features.staleness_ms >= 0.0

    def test_lead_gap_calculation(
        self,
        feature_builder: FeatureBuilder,
        sample_snapshot: MarketSnapshot,
        sample_spot_samples: list[SpotTick],
    ) -> None:
        """Lead gap should reflect Binance vs Chainlink difference."""
        features = feature_builder.compute_features(
            snapshot=sample_snapshot,
            spot_samples=sample_spot_samples,
            chainlink_price=50000.0,
            binance_price=50100.0,
        )
        
        # Lead gap should be ~20 bps (100 / 50000 * 10000)
        assert features.lead_gap_bps > 15.0
        assert features.lead_gap_bps < 25.0

    def test_z_score_calculation(
        self,
        feature_builder: FeatureBuilder,
        sample_snapshot: MarketSnapshot,
        sample_spot_samples: list[SpotTick],
    ) -> None:
        """Z-score should be positive when Chainlink > price_to_beat."""
        features = feature_builder.compute_features(
            snapshot=sample_snapshot,
            spot_samples=sample_spot_samples,
            chainlink_price=50500.0,  # Well above price_to_beat (50000)
            binance_price=50500.0,
        )
        
        assert features.z_score > 0.0

    def test_book_imbalance(
        self,
        feature_builder: FeatureBuilder,
        sample_snapshot: MarketSnapshot,
        sample_spot_samples: list[SpotTick],
    ) -> None:
        """Book imbalance should reflect bid/ask size difference."""
        features = feature_builder.compute_features(
            snapshot=sample_snapshot,
            spot_samples=sample_spot_samples,
            chainlink_price=50000.0,
            binance_price=50000.0,
        )
        
        # Bids: 100 + 200 + 150 = 450
        # Asks: 120 + 180 + 200 = 500
        # Imbalance: (450 - 500) / (450 + 500) ≈ -0.053
        assert -0.1 < features.book_imbalance < 0.0

    def test_spread_computation(
        self,
        feature_builder: FeatureBuilder,
        sample_snapshot: MarketSnapshot,
        sample_spot_samples: list[SpotTick],
    ) -> None:
        """Spread should be best ask - best bid."""
        features = feature_builder.compute_features(
            snapshot=sample_snapshot,
            spot_samples=sample_spot_samples,
            chainlink_price=50000.0,
            binance_price=50000.0,
        )
        
        # Best bid: 0.48, Best ask: 0.50, spread: 0.02
        assert features.spread_absolute == pytest.approx(0.02)
        # Spread in bps: 0.02 / 0.49 * 10000 ≈ 408 bps
        assert features.spread_bps > 400.0

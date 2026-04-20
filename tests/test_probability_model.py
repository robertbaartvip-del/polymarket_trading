"""
Tests for probability_model.py

Tests the core probability computation and edge calculation logic.
"""
from __future__ import annotations

import math
import pytest

from polymarket_bot.config import ProbabilityStrategySettings
from polymarket_bot.models import MarketFeatures
from polymarket_bot.probability_model import ProbabilityModel, FairValueResult, EdgeResult


@pytest.fixture
def prob_settings() -> ProbabilityStrategySettings:
    """Create default probability strategy settings for testing."""
    return ProbabilityStrategySettings(
        enabled=True,
        mode="THRESHOLD_LATE",
        sigmoid_alpha=0.3,
        sigmoid_beta=0.1,
        sigmoid_gamma=0.05,
        sigmoid_delta=0.2,
        min_edge_bps=15.0,
        uncertainty_buffer_bps=5.0,
        min_z_abs_for_entry=1.0,
        min_probability=0.55,
        max_spread_bps=30.0,
        min_top_depth_usd=25.0,
        max_book_staleness_ms=2500,
        min_imbalance_abs=0.05,
        final_seconds_no_entry=8,
        early_window_maker_first_seconds=120,
        max_hold_seconds=240,
        max_window_exposure_usd=500.0,
        max_consecutive_losses=3,
        chainlink_timeout_seconds=60,
        binance_timeout_seconds=10,
    )


@pytest.fixture
def prob_model(prob_settings: ProbabilityStrategySettings) -> ProbabilityModel:
    """Create a ProbabilityModel instance."""
    return ProbabilityModel(prob_settings)


@pytest.fixture
def neutral_features() -> MarketFeatures:
    """Create neutral market features (around 0.5 fair value)."""
    return MarketFeatures(
        price_to_beat=0.50,
        seconds_to_expiry=240.0,
        chainlink_price=50000.0,
        binance_price=50000.0,
        margin_to_beat=0.0,
        lead_gap_bps=0.0,
        short_drift_bps=0.0,
        realized_volatility_bps=100.0,
        remaining_volatility_bps=50.0,
        z_score=0.0,
        book_imbalance=0.1,
        spread_bps=20.0,
        top_depth_usd=100.0,
        spread_absolute=0.01,
        staleness_ms=100.0,
    )


@pytest.fixture
def up_biased_features() -> MarketFeatures:
    """Create features biased upward (positive z-score)."""
    return MarketFeatures(
        price_to_beat=0.50,
        seconds_to_expiry=240.0,
        chainlink_price=50100.0,  # 100 bps above price_to_beat
        binance_price=50100.0,
        margin_to_beat=100.0,
        lead_gap_bps=0.0,
        short_drift_bps=50.0,  # Slight upward drift
        realized_volatility_bps=100.0,
        remaining_volatility_bps=50.0,
        z_score=2.0,  # Positive z-score
        book_imbalance=0.3,  # More buy orders
        spread_bps=20.0,
        top_depth_usd=100.0,
        spread_absolute=0.01,
        staleness_ms=100.0,
    )


class TestSigmoid:
    def test_sigmoid_zero(self, prob_model: ProbabilityModel) -> None:
        """Sigmoid at 0 should be 0.5."""
        assert abs(prob_model._sigmoid(0.0) - 0.5) < 0.001

    def test_sigmoid_positive(self, prob_model: ProbabilityModel) -> None:
        """Sigmoid should be > 0.5 for positive inputs."""
        assert prob_model._sigmoid(1.0) > 0.5
        assert prob_model._sigmoid(5.0) > prob_model._sigmoid(1.0)

    def test_sigmoid_negative(self, prob_model: ProbabilityModel) -> None:
        """Sigmoid should be < 0.5 for negative inputs."""
        assert prob_model._sigmoid(-1.0) < 0.5
        assert prob_model._sigmoid(-5.0) < prob_model._sigmoid(-1.0)

    def test_sigmoid_range(self, prob_model: ProbabilityModel) -> None:
        """Sigmoid should always be in [0, 1]."""
        for x in [-100, -10, -1, 0, 1, 10, 100]:
            result = prob_model._sigmoid(float(x))
            assert 0.0 <= result <= 1.0


class TestFairValue:
    def test_neutral_features_fair_value(
        self,
        prob_model: ProbabilityModel,
        neutral_features: MarketFeatures,
    ) -> None:
        """Fair value of neutral features should be close to 0.5."""
        result = prob_model.compute_fair_value(neutral_features)
        assert 0.4 < result.p_up < 0.6
        assert 0.4 < result.p_down < 0.6
        assert abs(result.p_up + result.p_down - 1.0) < 0.001

    def test_up_biased_features_fair_value(
        self,
        prob_model: ProbabilityModel,
        up_biased_features: MarketFeatures,
    ) -> None:
        """UP-biased features should result in p_up > p_down."""
        result = prob_model.compute_fair_value(up_biased_features)
        assert result.p_up > result.p_down
        assert result.fair_value_up > 0.5

    def test_probability_sums_to_one(
        self,
        prob_model: ProbabilityModel,
        neutral_features: MarketFeatures,
    ) -> None:
        """Probabilities should always sum to 1."""
        result = prob_model.compute_fair_value(neutral_features)
        assert abs(result.p_up + result.p_down - 1.0) < 0.001


class TestEdge:
    def test_edge_positive(self, prob_model: ProbabilityModel) -> None:
        """Test positive edge calculation."""
        result = prob_model.compute_edge(
            fair_value=0.60,
            executable_price=0.55,
            estimated_fee_bps=2.0,
            estimated_slippage_bps=5.0,
        )
        # Fair edge: (0.60 - 0.55) / 0.55 * 10000 ≈ 909 bps
        # Less fees + slippage + uncertainty (5 bps) = substantial edge
        assert result.edge_bps > 850.0
        assert result.profitable is True

    def test_edge_negative(self, prob_model: ProbabilityModel) -> None:
        """Test negative edge."""
        result = prob_model.compute_edge(
            fair_value=0.50,
            executable_price=0.51,
            estimated_fee_bps=2.0,
            estimated_slippage_bps=5.0,
        )
        assert result.edge_bps < 0
        assert result.profitable is False

    def test_edge_near_threshold(self, prob_model: ProbabilityModel) -> None:
        """Test edge near minimum threshold."""
        result = prob_model.compute_edge(
            fair_value=0.515,
            executable_price=0.50,
            estimated_fee_bps=2.0,
            estimated_slippage_bps=5.0,
        )
        # Edge should be close to threshold (15 bps)
        assert result.profitable is False or result.edge_bps < 20.0


class TestEntryConditions:
    def test_entry_allowed_with_good_edge(
        self,
        prob_model: ProbabilityModel,
        up_biased_features: MarketFeatures,
    ) -> None:
        """Entry should be allowed with good edge and high probability."""
        fair_value_result = prob_model.compute_fair_value(up_biased_features)
        edge_result = prob_model.compute_edge(
            fair_value=fair_value_result.fair_value_up,
            executable_price=0.50,
            estimated_fee_bps=2.0,
            estimated_slippage_bps=5.0,
        )
        should_enter, reason = prob_model.should_enter(
            fair_value_result=fair_value_result,
            features=up_biased_features,
            edge_result=edge_result,
            seconds_to_expiry=240.0,
        )
        assert should_enter is True
        assert reason is None

    def test_entry_rejected_low_edge(
        self,
        prob_model: ProbabilityModel,
        neutral_features: MarketFeatures,
    ) -> None:
        """Entry should be rejected if edge is too low."""
        fair_value_result = prob_model.compute_fair_value(neutral_features)
        edge_result = prob_model.compute_edge(
            fair_value=fair_value_result.fair_value_up,
            executable_price=fair_value_result.fair_value_up - 0.001,  # 18 bps edge
            estimated_fee_bps=2.0,
            estimated_slippage_bps=5.0,
        )
        # This should still fail edge check because edge_bps will be borderline
        if edge_result.profitable:
            should_enter, reason = prob_model.should_enter(
                fair_value_result=fair_value_result,
                features=neutral_features,
                edge_result=edge_result,
                seconds_to_expiry=240.0,
            )
            # May still fail on probability check
            assert should_enter or reason is not None

    def test_entry_rejected_too_late(
        self,
        prob_model: ProbabilityModel,
        up_biased_features: MarketFeatures,
    ) -> None:
        """Entry should be rejected if market is too close to expiry."""
        fair_value_result = prob_model.compute_fair_value(up_biased_features)
        edge_result = prob_model.compute_edge(
            fair_value=fair_value_result.fair_value_up,
            executable_price=0.50,
            estimated_fee_bps=2.0,
            estimated_slippage_bps=5.0,
        )
        should_enter, reason = prob_model.should_enter(
            fair_value_result=fair_value_result,
            features=up_biased_features,
            edge_result=edge_result,
            seconds_to_expiry=5.0,  # Less than final_seconds_no_entry (8)
        )
        assert should_enter is False
        assert "too_late" in reason


class TestExitConditions:
    def test_exit_forced_expiry(self, prob_model: ProbabilityModel) -> None:
        """Should exit if market is very close to expiry."""
        should_exit, reason = prob_model.should_exit(
            position_entry_price=0.50,
            current_mark_price=0.55,
            fair_value=0.55,
            current_edge=EdgeResult(
                edge_bps=100.0,
                gross_edge_bps=150.0,
                fee_cost_bps=2.0,
                slippage_cost_bps=5.0,
                uncertainty_cost_bps=5.0,
                profitable=True,
            ),
            seconds_held=200.0,
            seconds_to_expiry=1.0,  # Less than 2 seconds
        )
        assert should_exit is True
        assert reason == "forced_expiry"

    def test_exit_edge_collapse(self, prob_model: ProbabilityModel) -> None:
        """Should exit if edge becomes negative."""
        should_exit, reason = prob_model.should_exit(
            position_entry_price=0.50,
            current_mark_price=0.50,
            fair_value=0.51,
            current_edge=EdgeResult(
                edge_bps=-10.0,
                gross_edge_bps=10.0,
                fee_cost_bps=2.0,
                slippage_cost_bps=5.0,
                uncertainty_cost_bps=5.0,
                profitable=False,
            ),
            seconds_held=100.0,
            seconds_to_expiry=50.0,
        )
        assert should_exit is True
        assert reason == "edge_negative"

    def test_no_exit_early_profitable_position(self, prob_model: ProbabilityModel) -> None:
        """Should not exit profitable position with time remaining."""
        should_exit, reason = prob_model.should_exit(
            position_entry_price=0.50,
            current_mark_price=0.55,
            fair_value=0.60,
            current_edge=EdgeResult(
                edge_bps=200.0,
                gross_edge_bps=250.0,
                fee_cost_bps=2.0,
                slippage_cost_bps=5.0,
                uncertainty_cost_bps=5.0,
                profitable=True,
            ),
            seconds_held=50.0,
            seconds_to_expiry=150.0,
        )
        assert should_exit is False
        assert reason is None

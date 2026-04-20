from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timedelta, timezone

from .config import ProbabilityStrategySettings
from .feature_engine import FeatureBuilder
from .models import (
    ExitDecision,
    MarketFeatures,
    MarketSnapshot,
    SpotTick,
    StrategyDecision,
    TradeSignal,
    TokenLabel,
    expiry_from_seconds,
    utc_now,
)
from .probability_model import EdgeResult, FairValueResult, ProbabilityModel


class ProbabilityStrategy:
    """
    Probability-based fair value strategy for BTC 5-minute markets.

    Entry logic:
    - Compute z-score, volatility, lead gap, drift, book imbalance
    - Compute fair value probability using sigmoid
    - Compute edge vs executable price, considering fees and slippage
    - Entry only if edge > min threshold, probability > min, and all guards pass

    Exit logic:
    - Exit when edge collapses
    - Exit when max hold time reached
    - Exit on forced expiry

    Modes:
    - MAKER_EARLY: In first N seconds, prefer maker (post-only), strict entry
    - THRESHOLD_LATE: As time progresses, increase aggression, allow taker
    """

    def __init__(self, settings: ProbabilityStrategySettings) -> None:
        self.settings = settings
        self.model = ProbabilityModel(settings)
        self.feature_builder = FeatureBuilder()
        self._last_entry_at: datetime | None = None
        self._entry_mode: str | None = None

    def analyze(
        self,
        snapshot: MarketSnapshot,
        spot_samples: Sequence[SpotTick],
        chainlink_price: float,
        binance_price: float,
    ) -> StrategyDecision:
        """
        Analyze market snapshot and generate strategy decision.

        Args:
            snapshot: Current market snapshot
            spot_samples: Recent BTC spot price history
            chainlink_price: BTC/USD price from Chainlink (truth feed)
            binance_price: BTC/USD price from Binance (lead signal)

        Returns:
            StrategyDecision with optional TradeSignal
        """
        # 1. Compute features
        try:
            features = self.feature_builder.compute_features(
                snapshot=snapshot,
                spot_samples=spot_samples,
                chainlink_price=chainlink_price,
                binance_price=binance_price,
            )
        except Exception as e:
            return StrategyDecision(
                signal=None,
                skip_reason=f"feature_computation_error: {str(e)[:50]}"
            )

        # 2. Compute fair value
        fair_value_result = self.model.compute_fair_value(features)

        # 3. Determine which side to trade
        if fair_value_result.p_up > fair_value_result.p_down:
            buy_label: TokenLabel = "UP"
            fair_value = fair_value_result.fair_value_up
        else:
            buy_label = "DOWN"
            fair_value = fair_value_result.fair_value_down

        # 4. Get executable prices
        state = snapshot.state_for(buy_label)
        executable_price = state.book.best_ask
        if executable_price is None:
            return StrategyDecision(
                signal=None,
                skip_reason="no_executable_price"
            )

        # 5. Compute edge
        fee_bps = 2.0  # TODO: parameterize
        slippage_bps = 5.0  # TODO: parameterize
        edge_result = self.model.compute_edge(
            fair_value=fair_value,
            executable_price=executable_price,
            estimated_fee_bps=fee_bps,
            estimated_slippage_bps=slippage_bps,
        )

        # 6. Check entry conditions
        seconds_to_expiry = snapshot.market.seconds_to_expiry or 0.0
        should_enter, entry_rejection = self.model.should_enter(
            fair_value_result=fair_value_result,
            features=features,
            edge_result=edge_result,
            seconds_to_expiry=seconds_to_expiry,
        )

        if not should_enter:
            return StrategyDecision(
                signal=None,
                skip_reason=entry_rejection or "entry_check_failed"
            )

        # 7. Determine order type (maker vs taker)
        post_only = self._should_use_post_only(snapshot.market.start_time)

        # 8. Generate signal
        signal = self._generate_signal(
            buy_label=buy_label,
            token_id=state.token_id,
            snapshot=snapshot,
            fair_value=fair_value,
            executable_price=executable_price,
            edge_result=edge_result,
            post_only=post_only,
            features=features,
            fair_value_result=fair_value_result,
        )

        return StrategyDecision(signal=signal, skip_reason=None)

    def exit_decision(
        self,
        entry_price: float,
        entry_label: TokenLabel,
        entry_timestamp: datetime,
        snapshot: MarketSnapshot,
        fair_value: float,
        current_edge_bps: float,
    ) -> ExitDecision | None:
        """
        Determine if position should be exited.

        Args:
            entry_price: Entry price
            entry_label: Entered position (UP or DOWN)
            entry_timestamp: When position was entered
            snapshot: Current market snapshot
            fair_value: Current fair value
            current_edge_bps: Current edge in basis points

        Returns:
            ExitDecision if exit warranted, None otherwise
        """
        state = snapshot.state_for(entry_label)
        exit_price = state.book.best_bid
        if exit_price is None:
            return None

        # Check exit triggers
        seconds_to_expiry = snapshot.market.seconds_to_expiry or 0.0
        seconds_held = (utc_now() - entry_timestamp).total_seconds()

        # 1. Edge collapse
        if current_edge_bps < 0:
            return ExitDecision(
                side="SELL",
                price=exit_price,
                post_only=False,
                reason="edge_negative"
            )

        # 2. Forced expiry
        if seconds_to_expiry <= 2.0:
            return ExitDecision(
                side="SELL",
                price=exit_price,
                post_only=False,
                reason="forced_expiry"
            )

        # 3. Max hold time
        if seconds_held >= self.settings.max_hold_seconds:
            return ExitDecision(
                side="SELL",
                price=exit_price,
                post_only=False,
                reason="max_hold_exceeded"
            )

        return None

    def _should_use_post_only(self, market_start_time: datetime | None) -> bool:
        """
        Determine if order should be post-only based on mode and time window.

        MAKER_EARLY: Always post-only
        THRESHOLD_LATE: Post-only if in early window
        """
        if self.settings.mode == "MAKER_EARLY":
            return True

        if market_start_time is None:
            return False

        seconds_since_start = (utc_now() - market_start_time).total_seconds()
        in_early_window = seconds_since_start < self.settings.early_window_maker_first_seconds
        return in_early_window

    def _generate_signal(
        self,
        buy_label: TokenLabel,
        token_id: str,
        snapshot: MarketSnapshot,
        fair_value: float,
        executable_price: float,
        edge_result: EdgeResult,
        post_only: bool,
        features: MarketFeatures,
        fair_value_result: FairValueResult,
    ) -> TradeSignal | None:
        """Generate a trade signal from decision inputs."""
        # Calculate target and stop prices
        target_price = min(fair_value + 0.02, 0.99)  # 2% target or 0.99, whichever is lower
        stop_price = max(fair_value - 0.03, 0.01)  # 3% stop or 0.01, whichever is higher

        now = utc_now()
        expires_at = now + timedelta(seconds=self.settings.max_hold_seconds)

        side_prob = (
            fair_value_result.p_up if buy_label == "UP"
            else fair_value_result.p_down
        )

        diagnostics = {
            "z_score": features.z_score,
            "margin_to_beat": features.margin_to_beat,
            "lead_gap_bps": features.lead_gap_bps,
            "short_drift_bps": features.short_drift_bps,
            "realized_vol_bps": features.realized_volatility_bps,
            "remaining_vol_bps": features.remaining_volatility_bps,
            "book_imbalance": features.book_imbalance,
            "spread_bps": features.spread_bps,
            "top_depth_usd": features.top_depth_usd,
            "staleness_ms": features.staleness_ms,
            "edge_bps": edge_result.edge_bps,
            "gross_edge_bps": edge_result.gross_edge_bps,
        }

        return TradeSignal(
            buy_label=buy_label,
            token_id=token_id,
            setup="probability_fair_value",
            entry_price=executable_price,
            target_price=target_price,
            stop_price=stop_price,
            expected_edge=edge_result.gross_edge_bps / 10000.0,
            estimated_cost=(edge_result.fee_cost_bps + edge_result.slippage_cost_bps) / 10000.0,
            confidence=side_prob,
            thesis=f"Fair value {fair_value:.3f}, z={features.z_score:.2f}, edge={edge_result.edge_bps:.1f}bps",
            invalidate_on_spot_breakout=False,
            post_only=post_only,
            expires_at=expires_at,
            diagnostics=diagnostics,
            fair_probability=side_prob,
            executable_entry=executable_price,
            edge_bps=edge_result.edge_bps,
            reason_code="probability_entry",
        )

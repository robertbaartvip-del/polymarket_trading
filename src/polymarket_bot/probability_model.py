from __future__ import annotations

import math
from dataclasses import dataclass

from .config import ProbabilityStrategySettings
from .models import MarketFeatures


@dataclass(slots=True)
class FairValueResult:
    """Result of fair value computation."""
    p_up: float  # probability of UP, in [0, 1]
    p_down: float  # probability of DOWN, in [0, 1]
    fair_value_up: float  # fair value price for UP token
    fair_value_down: float  # fair value price for DOWN token


@dataclass(slots=True)
class EdgeResult:
    """Result of edge computation."""
    edge_bps: float  # edge in basis points after all costs
    gross_edge_bps: float  # edge before fees
    fee_cost_bps: float  # fee cost component
    slippage_cost_bps: float  # slippage cost component
    uncertainty_cost_bps: float  # uncertainty buffer cost
    profitable: bool  # whether edge exceeds all costs


class ProbabilityModel:
    """Computes fair value and edge for probability-based trading."""

    def __init__(self, settings: ProbabilityStrategySettings) -> None:
        self.settings = settings

    def compute_fair_value(self, features: MarketFeatures) -> FairValueResult:
        """
        Compute fair value probabilities from market features.

        Model:
            z = (chainlink - price_to_beat) / remaining_vol
            pre_prob = sigmoid(alpha*z + beta*lead_gap + gamma*drift + delta*imbalance)
            p_up = pre_prob
            p_down = 1 - pre_prob

        Args:
            features: Computed market features

        Returns:
            FairValueResult with p_up, p_down, fair prices
        """
        # Compute combined signal
        z_signal = self.settings.sigmoid_alpha * features.z_score
        lead_signal = self.settings.sigmoid_beta * (features.lead_gap_bps / 10000.0)
        drift_signal = self.settings.sigmoid_gamma * (features.short_drift_bps / 10000.0)
        imbalance_signal = self.settings.sigmoid_delta * features.book_imbalance

        combined = z_signal + lead_signal + drift_signal + imbalance_signal

        # Apply sigmoid
        p_up = self._sigmoid(combined)
        p_down = 1.0 - p_up

        # Fair value prices (normalized to [0, 1])
        fair_value_up = p_up
        fair_value_down = p_down

        return FairValueResult(
            p_up=p_up,
            p_down=p_down,
            fair_value_up=fair_value_up,
            fair_value_down=fair_value_down,
        )

    def compute_edge(
        self,
        fair_value: float,
        executable_price: float,
        estimated_fee_bps: float,
        estimated_slippage_bps: float,
    ) -> EdgeResult:
        """
        Compute edge given fair value and executable price.

        Edge = fair_value - executable_price - fees - slippage - uncertainty_buffer
        All prices are normalized to [0, 1].
        All costs converted to basis points relative to executable price.

        Args:
            fair_value: Fair value price (0 to 1)
            executable_price: Executable price (0 to 1), e.g., best ask
            estimated_fee_bps: Estimated maker/taker fee in bps
            estimated_slippage_bps: Estimated slippage in bps

        Returns:
            EdgeResult with edge details
        """
        if executable_price <= 0:
            return EdgeResult(
                edge_bps=0.0,
                gross_edge_bps=0.0,
                fee_cost_bps=estimated_fee_bps,
                slippage_cost_bps=estimated_slippage_bps,
                uncertainty_cost_bps=self.settings.uncertainty_buffer_bps,
                profitable=False,
            )

        # Gross edge in price terms
        gross_edge_price = fair_value - executable_price

        # Convert to bps of executable price
        gross_edge_bps = (gross_edge_price / executable_price) * 10000.0

        # Total costs
        total_cost_bps = (
            estimated_fee_bps
            + estimated_slippage_bps
            + self.settings.uncertainty_buffer_bps
        )

        # Net edge
        edge_bps = gross_edge_bps - total_cost_bps

        profitable = edge_bps >= self.settings.min_edge_bps

        return EdgeResult(
            edge_bps=edge_bps,
            gross_edge_bps=gross_edge_bps,
            fee_cost_bps=estimated_fee_bps,
            slippage_cost_bps=estimated_slippage_bps,
            uncertainty_cost_bps=self.settings.uncertainty_buffer_bps,
            profitable=profitable,
        )

    def should_enter(
        self,
        fair_value_result: FairValueResult,
        features: MarketFeatures,
        edge_result: EdgeResult,
        seconds_to_expiry: float,
    ) -> tuple[bool, str | None]:
        """
        Determine if entry signal should be generated.

        Args:
            fair_value_result: Fair value probabilities
            features: Market features
            edge_result: Edge computation result
            seconds_to_expiry: Time left in market

        Returns:
            (should_enter, reason_code)
            reason_code is None if should_enter=True, otherwise rejection reason
        """
        # 1. Edge check
        if not edge_result.profitable:
            return False, f"edge_insufficient_{edge_result.edge_bps:.1f}bps"

        # 2. Z-score check
        if abs(features.z_score) < self.settings.min_z_abs_for_entry:
            return False, f"z_too_low_{abs(features.z_score):.2f}"

        # 3. Probability check
        max_prob = max(fair_value_result.p_up, fair_value_result.p_down)
        if max_prob < self.settings.min_probability:
            return False, f"prob_too_low_{max_prob:.3f}"

        # 4. Spread check
        if features.spread_bps > self.settings.max_spread_bps:
            return False, f"spread_too_wide_{features.spread_bps:.1f}bps"

        # 5. Depth check
        if features.top_depth_usd < self.settings.min_top_depth_usd:
            return False, f"depth_too_low_{features.top_depth_usd:.1f}usd"

        # 6. Book staleness check
        if features.staleness_ms > self.settings.max_book_staleness_ms:
            return False, f"book_stale_{features.staleness_ms:.0f}ms"

        # 7. Imbalance check
        if abs(features.book_imbalance) < self.settings.min_imbalance_abs:
            return False, f"imbalance_low_{abs(features.book_imbalance):.3f}"

        # 8. Time check (no entry in final seconds)
        if seconds_to_expiry < self.settings.final_seconds_no_entry:
            return False, f"too_late_{seconds_to_expiry:.1f}s"

        return True, None

    def should_exit(
        self,
        position_entry_price: float,
        current_mark_price: float,
        fair_value: float,
        current_edge: EdgeResult,
        seconds_held: float,
        seconds_to_expiry: float,
    ) -> tuple[bool, str | None]:
        """
        Determine if position should be exited.

        Exit triggers:
        - Edge collapse (edge now negative or < min threshold)
        - Time-based cleanup (max_hold_seconds exceeded)
        - Forced expiry exit (final seconds)

        Args:
            position_entry_price: Price we entered at
            current_mark_price: Current mark price
            fair_value: Current fair value
            current_edge: Current edge
            seconds_held: How long held
            seconds_to_expiry: Time remaining

        Returns:
            (should_exit, exit_reason)
        """
        # 1. Edge collapse
        if current_edge.edge_bps < 0:
            return True, "edge_negative"

        # 2. Forced expiry exit (in final 2 seconds)
        if seconds_to_expiry <= 2.0:
            return True, "forced_expiry"

        # 3. Max hold time exceeded
        if seconds_held >= self.settings.max_hold_seconds:
            return True, f"max_hold_{self.settings.max_hold_seconds}s"

        # 4. Fair value moved sharply against position
        # If we're long UP and fair_value drops significantly, exit
        # If we're long DOWN and fair_value rises significantly, exit
        # Use 50% retracement as threshold
        fair_move_bps = abs((fair_value - 0.5) / 0.5 * 10000.0)
        if fair_move_bps < 100.0:  # Fair value moved < 1%
            return False, None

        # Position is profitable, no forced exit
        return False, None

    @staticmethod
    def _sigmoid(x: float) -> float:
        """Sigmoid function: 1 / (1 + exp(-x)), result in (0, 1)."""
        # Clip to avoid overflow
        x = max(-500.0, min(500.0, x))
        return 1.0 / (1.0 + math.exp(-x))

    @staticmethod
    def sigmoid_derivative(x: float) -> float:
        """Derivative of sigmoid: sigmoid(x) * (1 - sigmoid(x))."""
        sig = ProbabilityModel._sigmoid(x)
        return sig * (1.0 - sig)

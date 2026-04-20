"""
Momentum/Continuation Strategy Engine for Polymarket BTC 5-minute markets.
Entry: best ask <= 0.85 (executable)
Exit: best bid >= 0.95 (take profit) or <= 0.78 (stop loss) or forced exit
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Any

from .config import MomentumStrategySettings
from .feature_engine import FeatureEngine
from .models import (
    MarketSnapshot,
    MomentumPosition,
    MomentumStrategySignal,
    MomentumTradeRecord,
    SpotSnapshot,
    utc_now,
)


class MomentumStrategyEngine:
    """Rule-based momentum strategy for BTC 5-minute markets."""

    def __init__(self, settings: MomentumStrategySettings) -> None:
        self.settings = settings
        self.feature_engine = FeatureEngine(
            entry_threshold=settings.entry_threshold,
            target_exit_threshold=settings.target_exit_threshold,
            stop_loss_threshold=settings.stop_loss_threshold,
            entry_range_min=settings.entry_range_min,
            entry_range_max=settings.entry_range_max,
            target_exit_range_min=settings.target_exit_range_min,
            target_exit_range_max=settings.target_exit_range_max,
            stop_loss_range_min=settings.stop_loss_range_min,
            stop_loss_range_max=settings.stop_loss_range_max,
            max_spread=settings.max_spread,
            min_entry_seconds_to_expiry=settings.min_entry_seconds_to_expiry,
            forced_exit_seconds=settings.forced_exit_seconds,
            max_position_usd=settings.max_position_usd,
            require_chainlink_alignment=settings.require_chainlink_alignment,
            chainlink_alignment_max_diff_bps=settings.chainlink_alignment_max_diff_bps,
            use_price_to_beat_filter=settings.use_price_to_beat_filter,
            price_to_beat_max_diff_bps=settings.price_to_beat_max_diff_bps,
            max_book_staleness_ms=settings.max_book_staleness_ms,
            min_depth_top3_usd=settings.min_depth_top3_usd,
            min_imbalance_for_entry=settings.min_imbalance_for_entry,
        )

    def evaluate_entry_signal(
        self,
        market_snapshot: MarketSnapshot,
        spot_snapshot: SpotSnapshot | None = None,
        price_to_beat: float | None = None,
        chainlink_reference: float | None = None,
        book_last_update_ms: float = 0.0,
    ) -> MomentumStrategySignal:
        """
        Evaluate if we should enter the momentum strategy.
        Returns signal with eligibility for each side.
        """
        features = self.feature_engine.compute_features(
            market_snapshot,
            spot_snapshot,
            price_to_beat,
            chainlink_reference,
            book_last_update_ms,
        )

        book_metrics = features["book_metrics"]
        
        return MomentumStrategySignal(
            market_id=market_snapshot.market.market_id,
            yes_eligible=features["trigger_yes_eligible"],
            no_eligible=features["trigger_no_eligible"],
            recommended_side=self.feature_engine.get_recommended_side(features),
            book_metrics=book_metrics,
            price_to_beat=price_to_beat,
            btc_spot_price=features["btc_spot"],
            btc_vs_reference_gap_bps=features["btc_vs_price_to_beat_gap_bps"],
            chainlink_alignment_score=features["chainlink_alignment_score"],
            seconds_to_expiry=features["seconds_to_expiry"],
            signal_timestamp=utc_now(),
            reasons_yes_blocked=features["yes_block_reasons"],
            reasons_no_blocked=features["no_block_reasons"],
        )

    def evaluate_exit_signal(
        self,
        position: MomentumPosition,
        market_snapshot: MarketSnapshot,
    ) -> tuple[bool, str | None]:
        """
        Evaluate if the position should be closed.
        Returns (should_exit, reason)
        
                Reasons:
                - "target_hit": best bid or recent price is >= TARGET_EXIT_RANGE_MIN.
                - "stop_loss": best bid or recent price is inside STOP_LOSS_RANGE_*.
                - None: no exit signal.

                Important: stop-loss only triggers when a reference is inside the configured stop band.
                A deep outlier bid far below STOP_LOSS_RANGE_MIN should not force a stop signal.
        """
        held_side_state = (
            market_snapshot.up if position.side == "YES" else market_snapshot.down
        )
        best_bid = held_side_state.book.best_bid
        recent = held_side_state.recent_price

        bid = float(best_bid) if best_bid is not None else None
        rec = float(recent) if recent is not None else None
        if bid is None and rec is None:
            return False, None

        sl_min = self.settings.stop_loss_range_min
        sl_max = self.settings.stop_loss_range_max
        stop_from_bid = bid is not None and sl_min <= bid <= sl_max
        # If bid is missing or is a deep outlier (common stale-book artifact like 0.01),
        # allow recent trade to drive the stop trigger when it is inside the configured band.
        bid_unreliable = bid is None or bid < (sl_min * 0.5)
        stop_from_recent = bid_unreliable and rec is not None and sl_min <= rec <= sl_max
        if stop_from_bid or stop_from_recent:
            return True, "stop_loss"

        high_ref = max(bid, rec) if bid is not None and rec is not None else (bid if bid is not None else rec)
        if high_ref is not None and high_ref >= self.settings.target_exit_range_min:
            return True, "target_hit"

        return False, None

    def create_position_from_signal(
        self,
        signal: MomentumStrategySignal,
        side: str,  # "YES" or "NO"
        size: float,
        market_snapshot: MarketSnapshot,
    ) -> MomentumPosition | None:
        """
        Create a new position from an entry signal.
        Returns None if unable to create (e.g., best ask not available).
        """
        market = market_snapshot.market
        
        # Get the executable entry price (best ask for that side)
        if side == "YES":
            best_ask = signal.book_metrics.best_ask_yes
            if not signal.yes_eligible:
                return None
        else:
            best_ask = signal.book_metrics.best_ask_no
            if not signal.no_eligible:
                return None

        if best_ask is None:
            return None

        position_id = str(uuid.uuid4())
        now =utc_now()
        seconds_to_expiry = market.seconds_to_expiry or 0.0

        return MomentumPosition(
            position_id=position_id,
            market_id=market.market_id,
            side=side,
            size=size,
            entry_executable_price=best_ask,
            entry_price_target=self.settings.target_exit_range_min,
            entry_stop_loss=self.settings.stop_loss_range_max,
            entry_timestamp=now,
            seconds_to_expiry_at_entry=seconds_to_expiry,
            spread_at_entry=(
                signal.book_metrics.spread_yes
                if side == "YES"
                else signal.book_metrics.spread_no
            ),
            price_to_beat_at_entry=signal.price_to_beat,
            btc_spot_at_entry=signal.btc_spot_price,
            chainlink_ref_at_entry=None,  # Not tracking in signal
            entry_reason=f"best_ask_{best_ask:.4f}",
        )

    def evaluate_position_pnl(
        self,
        position: MomentumPosition,
        current_best_bid: float | None,
    ) -> None:
        """Update position's unrealized PnL based on current market."""
        if current_best_bid is None or not position.filled:
            position.unrealized_pnl = 0.0
            return

        avg_entry = position.avg_fill_price or position.entry_executable_price
        position.unrealized_pnl = (current_best_bid - avg_entry) * position.filled_size

    def close_position(
        self,
        position: MomentumPosition,
        exit_reason: str,
        exit_price: float | None,
        market_snapshot: MarketSnapshot,
    ) -> MomentumTradeRecord | None:
        """
        Close a position and generate a trade record.
        Returns the completed trade record.
        """
        market = market_snapshot.market
        position.exit_timestamp = utc_now()
        position.exit_reason = exit_reason
        position.exit_executable_price = exit_price

        seconds_to_expiry = market.seconds_to_expiry or 0.0
        position.exit_seconds_to_expiry = seconds_to_expiry

        # Mark flags
        position.target_hit = exit_reason == "target_hit"
        position.stop_loss_hit = exit_reason == "stop_loss"
        position.forced_exit = exit_reason == "forced_exit"

        # Calculate PnL
        realized_pnl = None
        if exit_price is not None and position.filled:
            avg_entry = position.avg_fill_price or position.entry_executable_price
            realized_pnl = (exit_price - avg_entry) * position.filled_size

        reached_target = position.target_hit

        time_held = (position.exit_timestamp - position.entry_timestamp).total_seconds()

        return MomentumTradeRecord(
            trade_id=position.position_id,
            market_id=position.market_id,
            side=position.side,
            size=position.size,
            entry_executable_price=position.entry_executable_price,
            entry_target_price=position.entry_price_target,
            entry_stop_loss=position.entry_stop_loss,
            entry_timestamp=position.entry_timestamp,
            seconds_to_expiry_at_entry=position.seconds_to_expiry_at_entry,
            spread_at_entry=position.spread_at_entry,
            price_to_beat=position.price_to_beat_at_entry,
            btc_spot_entry=position.btc_spot_at_entry,
            chainlink_ref_entry=position.chainlink_ref_at_entry,
            entry_reason=position.entry_reason,
            exit_executable_price=exit_price,
            exit_timestamp=position.exit_timestamp,
            exit_reason=exit_reason,
            exit_seconds_to_expiry=seconds_to_expiry,
            target_hit=position.target_hit,
            stop_loss_hit=position.stop_loss_hit,
            forced_exit=position.forced_exit,
            realized_pnl_usd=realized_pnl,
            reached_target_before_forced_exit=reached_target,
            time_to_exit_sec=time_held,
        )

    def should_allow_new_entry(
        self,
        last_exit_time: datetime | None,
        last_exit_was_loss: bool,
    ) -> bool:
        """
        Check if enough cooldown has passed to allow new entry.
        Longer cooldown required after losses.
        """
        if last_exit_time is None:
            return True

        now = utc_now()
        time_since_exit = (now - last_exit_time).total_seconds()

        if last_exit_was_loss:
            # Longer cooldown after loss
            return time_since_exit >= self.settings.post_loss_cooldown_sec
        else:
            # Shorter cooldown after normal exit
            return time_since_exit >= self.settings.post_exit_cooldown_sec

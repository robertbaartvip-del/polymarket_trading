"""
Momentum Strategy Controller.
Orchestrates the full lifecycle of momentum trades: entry, exit, tracking, persistence.
Integrates with paper and live trading modes.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from .config import MomentumStrategySettings
from .models import (
    MarketSnapshot,
    MomentumPosition,
    MomentumStrategySignal,
    MomentumTradeRecord,
    SpotSnapshot,
    utc_now,
)
from .momentum_broker import MomentumBroker
from .momentum_repository import MomentumTradeRepository
from .momentum_strategy import MomentumStrategyEngine


logger = logging.getLogger(__name__)


class MomentumController:
    """
    Main controller for momentum strategy.
    Manages positions, evaluates signals, simulates fills, and persists trades.
    """

    def __init__(
        self,
        settings: MomentumStrategySettings,
        db_path: str = "logs/momentum_trades.db",
        is_live: bool = False,
    ) -> None:
        self.settings = settings
        self.is_live = is_live
        self.engine = MomentumStrategyEngine(settings)
        self.broker = MomentumBroker()
        self.repository = MomentumTradeRepository(db_path)
        
        # Tracking state
        self.last_exit_timestamp: datetime | None = None
        self.last_exit_was_loss: bool = False
        self.current_signal: MomentumStrategySignal | None = None
        
        logger.info(
            "MomentumController initialized (live=%s, entry_range=[%.2f,%.2f], target_range=[%.2f,%.2f], stop_range=[%.2f,%.2f])",
            is_live,
            settings.entry_range_min,
            settings.entry_range_max,
            settings.target_exit_range_min,
            settings.target_exit_range_max,
            settings.stop_loss_range_min,
            settings.stop_loss_range_max,
        )

    def evaluate_market(
        self,
        market_snapshot: MarketSnapshot,
        spot_snapshot: SpotSnapshot | None = None,
        price_to_beat: float | None = None,
        chainlink_reference: float | None = None,
        book_last_update_ms: float = 0.0,
    ) -> MomentumStrategySignal:
        """
        Evaluate current market state for entry signals.
        Returns signal with eligibility for each side.
        """
        signal = self.engine.evaluate_entry_signal(
            market_snapshot,
            spot_snapshot,
            price_to_beat,
            chainlink_reference,
            book_last_update_ms,
        )
        self.current_signal = signal
        
        logger.debug(
            "Market evaluation market_id=%s yes_eligible=%s no_eligible=%s recommended=%s",
            market_snapshot.market.market_id,
            signal.yes_eligible,
            signal.no_eligible,
            signal.recommended_side,
        )
        
        return signal

    def try_entry(
        self,
        market_snapshot: MarketSnapshot,
        side: str,  # "YES" or "NO"
        size: float,
    ) -> MomentumPosition | None:
        """
        Attempt to enter a long position on the given side.
        Returns the new position if successful, None if blocked.
        """
        # Check cooldown
        if not self.engine.should_allow_new_entry(self.last_exit_timestamp, self.last_exit_was_loss):
            logger.info(
                "Entry blocked by cooldown last_exit=%s was_loss=%s",
                self.last_exit_timestamp,
                self.last_exit_was_loss,
            )
            return None
        
        # Check if already have position
        if self.broker.get_active_position(market_snapshot.market.market_id):
            logger.info("Entry blocked: already have active position")
            return None
        
        # Create position
        if not self.current_signal:
            logger.warning("No current signal available for entry")
            return None
        
        position = self.engine.create_position_from_signal(
            self.current_signal,
            side,
            size,
            market_snapshot,
        )
        
        if position is None:
            logger.warning("Failed to create position (no executable price)")
            return None
        
        # Record position
        self.broker.record_position(position)
        logger.info(
            "Entry signal markets_id=%s side=%s size=%.2f price=%.4f",
            market_snapshot.market.market_id,
            side,
            size,
            position.entry_executable_price,
        )
        
        return position

    def update_position(
        self,
        market_snapshot: MarketSnapshot,
    ) -> MomentumPosition | None:
        """
        Update the current position based on market state.
        Simulates fills (paper mode) or queries live fills.
        Returns updated position if active.
        """
        position = self.broker.get_active_position(market_snapshot.market.market_id)
        if not position:
            return None
        
        # Get market book for held side
        held_book = (
            market_snapshot.up.book
            if position.side == "YES"
            else market_snapshot.down.book
        )
        
        # Paper mode: simulate fills
        if not self.is_live:
            if not position.filled:
                self.broker.simulate_entry_fill(position, market_snapshot)
        
        # Update unrealized PnL
        best_bid = held_book.best_bid
        self.engine.evaluate_position_pnl(position, best_bid)
        
        return position

    def evaluate_exit(
        self,
        market_snapshot: MarketSnapshot,
    ) -> tuple[bool, str | None]:
        """
        Evaluate if current position should be closed.
        Returns (should_exit, reason).
        """
        position = self.broker.get_active_position(market_snapshot.market.market_id)
        if not position:
            return False, None
        
        should_exit, reason = self.engine.evaluate_exit_signal(position, market_snapshot)
        
        if should_exit:
            logger.debug(
                "Exit signal position_id=%s reason=%s",
                position.position_id,
                reason,
            )
        
        return should_exit, reason

    def execute_exit(
        self,
        market_snapshot: MarketSnapshot,
        reason: str,
        *,
        live_exit_price: float | None = None,
    ) -> MomentumTradeRecord | None:
        """
        Close the current position and record the trade.
        Returns the persisted trade record (or None if no active position).
        """
        position = self.broker.get_active_position(market_snapshot.market.market_id)
        if not position:
            return None
        
        # Get exit price
        held_book = (
            market_snapshot.up.book
            if position.side == "YES"
            else market_snapshot.down.book
        )
        exit_price = live_exit_price if live_exit_price is not None else held_book.best_bid
        
        # Paper mode: simulate exit fill
        if not self.is_live:
            if position.filled and exit_price:
                position.exit_executable_price = exit_price
        elif live_exit_price is not None and position.filled:
            position.exit_executable_price = live_exit_price
        
        # Generate trade record
        trade_record = self.engine.close_position(
            position,
            reason,
            exit_price,
            market_snapshot,
        )
        
        if trade_record:
            # Persist trade
            self.repository.save_trade(trade_record)
            
            # Update last exit tracking
            self.last_exit_timestamp = utc_now()
            self.last_exit_was_loss = (trade_record.realized_pnl_usd or 0.0) <= 0.0
            
            logger.info(
                "Position closed market_id=%s side=%s reason=%s pnl=%.2f",
                position.market_id,
                position.side,
                reason,
                trade_record.realized_pnl_usd or 0.0,
            )
        
        # Move position to closed
        self.broker.close_position(position.position_id)

        return trade_record

    def get_active_position(self, market_id: str) -> MomentumPosition | None:
        """Get current active position for market."""
        return self.broker.get_active_position(market_id)

    def get_all_positions(self) -> list[MomentumPosition]:
        """Get all positions (active + closed in this session)."""
        return self.broker.get_all_positions()

    def get_performance_summary(self) -> dict[str, Any]:
        """Get overall performance from repository."""
        return self.repository.get_performance_summary()

    def get_recent_trades(self, limit: int = 100) -> list:
        """Get recent closed trades from repository."""
        trades = self.repository.get_recent_trades(limit)
        return [
            {
                "trade_id": t.trade_id,
                "market_id": t.market_id,
                "side": t.side,
                "entry_price": t.entry_executable_price,
                "exit_price": t.exit_executable_price,
                "pnl": t.realized_pnl_usd,
                "exit_reason": t.exit_reason,
                "target_hit": t.target_hit,
                "stop_loss_hit": t.stop_loss_hit,
                "forced_exit": t.forced_exit,
            }
            for t in trades
        ]

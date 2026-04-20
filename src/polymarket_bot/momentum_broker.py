"""
Broker for momentum strategy paper trading.
Uses executable orderbook prices (best ask for entry, best bid for exit).
"""
from __future__ import annotations

from datetime import datetime
import uuid

from .models import (
    MarketSnapshot,
    MomentumPosition,
    utc_now,
)


class MomentumBroker:
    """Paper trading broker for momentum strategy positions."""

    def __init__(self) -> None:
        self.positions: dict[str, MomentumPosition] = {}
        self.closed_positions: list[MomentumPosition] = []

    def simulate_entry_fill(
        self,
        position: MomentumPosition,
        market_snapshot: MarketSnapshot,
    ) -> bool:
        """
        Simulate filling an entry order using best ask.
        Returns True if filled, False otherwise.
        """
        # Get the market side book
        if position.side == "YES":
            book = market_snapshot.up.book
        else:
            book = market_snapshot.down.book

        best_ask = book.best_ask
        if best_ask is None:
            return False

        # Entry fills at best ask (or better, in our case at the exact ask price)
        if position.entry_executable_price <= best_ask + 0.001:  # small tolerance
            position.filled = True
            position.filled_size = position.size
            position.avg_fill_price = best_ask  # Simulated fill at current best ask
            return True

        return False

    def simulate_exit_fill(
        self,
        position: MomentumPosition,
        market_snapshot: MarketSnapshot,
    ) -> bool:
        """
        Simulate filling an exit order using best bid.
        Returns True if filled, False otherwise.
        """
        if not position.filled:
            return False

        # Get the market side book
        if position.side == "YES":
            book = market_snapshot.up.book
        else:
            book = market_snapshot.down.book

        best_bid = book.best_bid
        if best_bid is None:
            return False

        # Exit fills at best bid (we're selling, so we get the best bid)
        # Position.exit_executable_price is set by the strategy engine
        position.exit_executable_price = best_bid
        position.filled = False  # Position no longer held
        return True

    def record_position(self, position: MomentumPosition) -> None:
        """Record an active position."""
        self.positions[position.position_id] = position

    def close_position(self, position_id: str) -> MomentumPosition | None:
        """Move position from active to closed."""
        if position_id in self.positions:
            pos = self.positions.pop(position_id)
            self.closed_positions.append(pos)
            return pos
        return None

    def get_active_position(self, market_id: str) -> MomentumPosition | None:
        """Get the active position for a market (if any)."""
        for pos in self.positions.values():
            if pos.market_id == market_id and not pos.exit_timestamp:
                return pos
        return None

    def get_closed_positions(self, market_id: str | None = None) -> list[MomentumPosition]:
        """Get closed positions for a market or all markets."""
        if market_id is None:
            return list(self.closed_positions)
        return [pos for pos in self.closed_positions if pos.market_id == market_id]

    def get_all_positions(self) -> list[MomentumPosition]:
        """Get all positions (active + closed)."""
        return list(self.positions.values()) + self.closed_positions

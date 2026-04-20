"""
Backtest service for momentum strategy.
Evaluates strategy performance on historical data.
"""
from __future__ import annotations

from typing import Any

from .momentum_repository import MomentumTradeRepository
from .models import MomentumTradeRecord


class BacktestService:
    """Backtest and analyze momentum strategy performance."""

    def __init__(self, repo: MomentumTradeRepository) -> None:
        self.repo = repo

    def run_strategy_backtest(
        self,
        trades: list[MomentumTradeRecord] | None = None,
    ) -> dict[str, Any]:
        """
        Run backtest on trades from repository or provided list.
        Returns comprehensive backtest results.
        """
        if trades is None:
            trades = self.repo.get_recent_trades(limit=10000)

        if not trades:
            return self._empty_backtest_result()

        # Calculate metrics
        total_signals = len(trades)
        total_entries = len([t for t in trades if t.entry_timestamp])
        total_target_hits = len([t for t in trades if t.target_hit])
        total_stop_losses = len([t for t in trades if t.stop_loss_hit])
        total_forced_exits = len([t for t in trades if t.forced_exit])
        total_reached_target_before_forced = len(
            [t for t in trades if t.reached_target_before_forced_exit]
        )

        # PnL calculations
        total_pnl = sum(t.realized_pnl_usd or 0.0 for t in trades)
        total_fees = sum(t.fees_usd or 0.0 for t in trades)
        winners = [t for t in trades if (t.realized_pnl_usd or 0.0) > 0]
        losers = [t for t in trades if (t.realized_pnl_usd or 0.0) <= 0]

        # Time to exit stats
        times_to_exit = [
            t.time_to_exit_sec for t in trades if t.time_to_exit_sec is not None
        ]
        avg_time_to_exit = (
            sum(times_to_exit) / len(times_to_exit) if times_to_exit else None
        )

        # Entry/exit price stats
        entry_prices = [t.entry_executable_price for t in trades]
        avg_entry_price = sum(entry_prices) / len(entry_prices) if entry_prices else None

        target_hit_exits = [
            t.exit_executable_price for t in trades if t.target_hit and t.exit_executable_price
        ]
        avg_target_exit = (
            sum(target_hit_exits) / len(target_hit_exits) if target_hit_exits else None
        )

        stop_loss_exits = [
            t.exit_executable_price for t in trades if t.stop_loss_hit and t.exit_executable_price
        ]
        avg_stop_loss_exit = (
            sum(stop_loss_exits) / len(stop_loss_exits) if stop_loss_exits else None
        )

        forced_exits = [
            t.exit_executable_price for t in trades if t.forced_exit and t.exit_executable_price
        ]
        avg_forced_exit = (
            sum(forced_exits) / len(forced_exits) if forced_exits else None
        )

        # Return comprehensive results
        return {
            "total_signals": total_signals,
            "total_entries": total_entries,
            "total_target_hits": total_target_hits,
            "total_stop_losses": total_stop_losses,
            "total_forced_exits": total_forced_exits,
            "reached_target_before_forced": total_reached_target_before_forced,
            "success_rate_85_to_95_before_forced_exit": (
                total_reached_target_before_forced / total_entries
                if total_entries > 0
                else  0.0
            ),
            "avg_time_to_exit_sec": avg_time_to_exit,
            "avg_entry_price": avg_entry_price,
            "avg_target_hit_exit_price": avg_target_exit,
            "avg_forced_exit_price": avg_forced_exit,
            "avg_stop_loss_exit_price": avg_stop_loss_exit,
            "total_pnl_usd": total_pnl,
            "total_fees_usd": total_fees,
            "total_net_pnl_usd": total_pnl - total_fees,
            "winner_count": len(winners),
            "loser_count": len(losers),
            "win_rate": (len(winners) / total_entries if total_entries > 0 else 0.0),
            "avg_winner_usd": (
                sum(t.realized_pnl_usd or 0.0 for t in winners) / len(winners)
                if winners
                else 0.0
            ),
            "avg_loser_usd": (
                sum(t.realized_pnl_usd or 0.0 for t in losers) / len(losers)
                if losers
                else 0.0
            ),
            "max_drawdown_usd": min([t.realized_pnl_usd or 0.0 for t in trades]) if trades else 0.0,
            "max_win_usd": max([t.realized_pnl_usd or 0.0 for t in trades]) if trades else 0.0,
            "min_loss_usd": min([t.realized_pnl_usd or 0.0 for t in losers]) if losers else 0.0,
        }

    def _empty_backtest_result(self) -> dict[str, Any]:
        """Return empty backtest result template."""
        return {
            "total_signals": 0,
            "total_entries": 0,
            "total_target_hits": 0,
            "total_stop_losses": 0,
            "total_forced_exits": 0,
            "reached_target_before_forced": 0,
            "success_rate_85_to_95_before_forced_exit": 0.0,
            "avg_time_to_exit_sec": None,
            "avg_entry_price": None,
            "avg_target_hit_exit_price": None,
            "avg_forced_exit_price": None,
            "avg_stop_loss_exit_price": None,
            "total_pnl_usd": 0.0,
            "total_fees_usd": 0.0,
            "total_net_pnl_usd": 0.0,
            "winner_count": 0,
            "loser_count": 0,
            "win_rate": 0.0,
            "avg_winner_usd": 0.0,
            "avg_loser_usd": 0.0,
            "max_drawdown_usd": 0.0,
            "max_win_usd": 0.0,
            "min_loss_usd": 0.0,
        }

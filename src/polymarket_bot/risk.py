from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone

from .config import RiskSettings
from .models import InfrastructureStatus, Position, RiskSnapshot, TokenLabel


@dataclass(slots=True)
class DailyRiskState:
    trading_day: str
    daily_realized_pnl: float = 0.0
    consecutive_losses: int = 0


@dataclass(slots=True)
class WindowRiskState:
    """Risk tracking for a single 5-minute market window."""
    market_id: str
    window_start_time: datetime
    window_end_time: datetime
    total_notional_entered: float = 0.0
    num_trades: int = 0
    window_pnl: float = 0.0


class RiskManager:
    def __init__(self, settings: RiskSettings) -> None:
        self.settings = settings
        self.state = DailyRiskState(trading_day=_utc_day())
        self.window_states: dict[str, WindowRiskState] = {}  # keyed by market_id

    def position_size(self, entry_price: float, tick_size: float, min_order_size: float) -> float:
        self._roll_day_if_needed()
        risk_budget = self.settings.bankroll_usd * self.settings.risk_per_trade_pct
        notional = min(max(risk_budget, self.settings.min_notional_usd), self.settings.max_notional_usd)
        raw_size = notional / max(entry_price, tick_size)
        if raw_size < min_order_size:
            return 0.0
        return float(int(raw_size))

    def can_trade(self, open_positions: int) -> RiskSnapshot:
        self._roll_day_if_needed()
        if open_positions >= self.settings.max_open_positions:
            return RiskSnapshot(self.state.daily_realized_pnl, self.state.consecutive_losses, True, "max_open_positions")
        if self.state.consecutive_losses >= self.settings.stop_after_consecutive_losses:
            return RiskSnapshot(self.state.daily_realized_pnl, self.state.consecutive_losses, True, "consecutive_losses")
        max_daily_loss = self.settings.bankroll_usd * self.settings.max_daily_loss_pct
        if self.state.daily_realized_pnl <= -max_daily_loss:
            return RiskSnapshot(self.state.daily_realized_pnl, self.state.consecutive_losses, True, "max_daily_loss")
        return RiskSnapshot(self.state.daily_realized_pnl, self.state.consecutive_losses, False, None)

    def record_closed_trade(self, pnl: float) -> None:
        self._roll_day_if_needed()
        self.state.daily_realized_pnl += pnl
        if pnl < 0:
            self.state.consecutive_losses += 1
        else:
            self.state.consecutive_losses = 0

    def snapshot(self, open_positions: int) -> RiskSnapshot:
        return self.can_trade(open_positions)

    def assess_entry(
        self,
        *,
        market_id: str,
        side: TokenLabel,
        size: float,
        entry_price: float,
        open_position: Position | None,
        infrastructure: InfrastructureStatus,
    ) -> RiskSnapshot:
        baseline = self.can_trade(1 if open_position and not open_position.closed else 0)
        if baseline.blocked:
            return baseline

        if infrastructure.degraded:
            return RiskSnapshot(
                self.state.daily_realized_pnl,
                self.state.consecutive_losses,
                True,
                "infra_kill_switch",
            )

        projected_notional = size * entry_price
        if projected_notional > self.settings.max_position_per_market:
            return RiskSnapshot(
                self.state.daily_realized_pnl,
                self.state.consecutive_losses,
                True,
                "max_position_per_market",
            )

        if open_position and not open_position.closed:
            current_side_notional = (open_position.avg_entry_price or open_position.entry_price) * max(
                open_position.filled_size or open_position.size,
                0.0,
            )
            if open_position.market_id == market_id and current_side_notional + projected_notional > self.settings.max_position_per_market:
                return RiskSnapshot(
                    self.state.daily_realized_pnl,
                    self.state.consecutive_losses,
                    True,
                    "market_position_limit",
                )
            if open_position.label == side and current_side_notional + projected_notional > self.settings.max_exposure_per_side_usd:
                return RiskSnapshot(
                    self.state.daily_realized_pnl,
                    self.state.consecutive_losses,
                    True,
                    "side_exposure_limit",
                )

        if projected_notional > self.settings.max_exposure_per_side_usd:
            return RiskSnapshot(
                self.state.daily_realized_pnl,
                self.state.consecutive_losses,
                True,
                "side_exposure_limit",
            )

        return RiskSnapshot(self.state.daily_realized_pnl, self.state.consecutive_losses, False, None)

    def record_window_entry(
        self,
        market_id: str,
        window_start: datetime,
        window_end: datetime,
        notional: float,
    ) -> bool:
        """
        Record entry into a market window and check exposure limits.
        
        Args:
            market_id: Market identifier
            window_start: Window start time
            window_end: Window end time
            notional: Notional amount being entered (size * price)
            
        Returns:
            True if entry is allowed, False if window exposure exceeded
        """
        # Get or create window state
        if market_id not in self.window_states:
            self.window_states[market_id] = WindowRiskState(
                market_id=market_id,
                window_start_time=window_start,
                window_end_time=window_end,
                total_notional_entered=0.0,
                num_trades=0,
            )
        
        ws = self.window_states[market_id]
        
        # Check if window is still active (not expired)
        now = datetime.now(timezone.utc)
        if now >= ws.window_end_time:
            # Window expired, reset
            ws.total_notional_entered = 0.0
            ws.num_trades = 0
            ws.window_pnl = 0.0
            ws.window_start_time = window_start
            ws.window_end_time = window_end
        
        # Check window exposure limit (if configured)
        max_window_exposure = getattr(self.settings, 'max_window_exposure_usd', None)
        if max_window_exposure and max_window_exposure > 0:
            if ws.total_notional_entered + notional > max_window_exposure:
                return False
        
        # Record the entry
        ws.total_notional_entered += notional
        ws.num_trades += 1
        return True

    def record_window_pnl(self, market_id: str, pnl: float) -> None:
        """Record P&L for a closed position in a window."""
        if market_id in self.window_states:
            self.window_states[market_id].window_pnl += pnl

    def _roll_day_if_needed(self) -> None:
        current_day = _utc_day()
        if self.state.trading_day != current_day:
            self.state = DailyRiskState(trading_day=current_day)


def _utc_day() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")

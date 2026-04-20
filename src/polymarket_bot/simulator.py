from __future__ import annotations

import asyncio
from collections import deque
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timezone
import logging
from typing import Any

from .clients.spot_coinbase import CoinbaseSpotClient
from .config import BotSettings, RiskSettings
from .execution import PaperExecutionEngine
from .exceptions import ApiError, DiscoveryError
from .logger import TradeJournal
from .market_discovery import GammaMarketDiscovery, should_refresh_market
from .models import OrderIntent, Position, StrategyDecision
from .orderbook import PolymarketOrderBookClient
from .risk import RiskManager
from .strategy import ContrarianStrategy


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(slots=True)
class SimulationEvent:
    timestamp: str
    type: str
    message: str
    payload: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class EquityPoint:
    timestamp: str
    equity: float
    cash_balance: float
    realized_pnl: float
    unrealized_pnl: float


@dataclass(slots=True)
class ClosedTrade:
    closed_at: str
    market_id: str
    market_slug: str | None
    label: str
    setup: str | None
    size: float
    entry_price: float
    exit_price: float
    pnl: float
    thesis: str
    outcome: str
    cash_balance_after: float
    reserved_cash_after: float
    success_rate_after: float


@dataclass(slots=True)
class SimulationState:
    running: bool = False
    session_id: str | None = None
    started_at: str | None = None
    virtual_bankroll: float = 0.0
    cash_balance: float = 0.0
    reserved_cash: float = 0.0
    equity: float = 0.0
    realized_pnl: float = 0.0
    unrealized_pnl: float = 0.0
    trade_count: int = 0
    win_count: int = 0
    loss_count: int = 0
    last_action: str = "idle"
    latest_skip_reason: str | None = None
    last_error: str | None = None
    current_market_slug: str | None = None
    current_market_question: str | None = None
    current_spot_price: float | None = None
    open_position: dict[str, Any] | None = None
    open_orders: list[dict[str, Any]] = field(default_factory=list)
    equity_curve: list[dict[str, Any]] = field(default_factory=list)
    trade_history: list[dict[str, Any]] = field(default_factory=list)
    recent_events: list[dict[str, Any]] = field(default_factory=list)


class SimulationSession:
    def __init__(self, settings: BotSettings, journal: TradeJournal, bankroll: float) -> None:
        self.settings = settings
        self.journal = journal
        self.discovery = GammaMarketDiscovery(settings.api, settings.discovery)
        self.orderbook = PolymarketOrderBookClient(settings.api)
        self.spot = CoinbaseSpotClient(settings.api)
        self.strategy = ContrarianStrategy(settings.strategy)
        self.execution = PaperExecutionEngine()
        self.risk = RiskManager(_risk_settings_with_bankroll(settings.risk, bankroll))
        self.bankroll = bankroll
        self.cash_balance = bankroll
        self.reserved_cash = 0.0
        self.position: Position | None = None
        self.market = None
        self.task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()
        self._last_discovery_monotonic = 0.0
        self._last_logged_skip_reason: str | None = None
        self._last_error_message: str | None = None
        self._events: deque[SimulationEvent] = deque(maxlen=120)
        self._equity_curve: deque[EquityPoint] = deque(maxlen=240)
        self._trade_history: deque[ClosedTrade] = deque(maxlen=100)
        self._traded_market_ids: set[str] = set()
        self._lock = asyncio.Lock()
        self._logger = logging.getLogger("polymarket_bot")
        self._last_market_log: tuple[str | None, float | None, float | None] | None = None
        self._last_strategy_log: tuple[str | None, str | None] | None = None
        self._last_threshold_log: tuple[str, str, str] | None = None
        self.session_id = f"sim-{int(_utc_now().timestamp())}"
        self.started_at = _utc_now().isoformat()
        self.state = SimulationState(
            running=False,
            session_id=self.session_id,
            started_at=self.started_at,
            virtual_bankroll=bankroll,
            cash_balance=bankroll,
            equity=bankroll,
        )

    async def start(self) -> None:
        async with self._lock:
            if self.task is not None and not self.task.done():
                return
            self._stop_event.clear()
            self.state.running = True
            self.task = asyncio.create_task(self._run_loop())
            self._record_event("session", f"Simulation started with ${self.bankroll:,.2f}")

    async def stop(self) -> None:
        self._stop_event.set()
        task = self.task
        if task is not None:
            try:
                await task
            except asyncio.CancelledError:
                pass
            except Exception as exc:
                self._record_error(f"simulator_task_failed:{exc}")
        self.state.running = False
        self._record_event("session", "Simulation stopped")

    async def close(self) -> None:
        await self.stop()
        await self.discovery.close()
        await self.orderbook.close()
        await self.spot.close()
        await self.execution.close()

    async def snapshot(self) -> dict[str, Any]:
        self._refresh_state_snapshot()
        return asdict(self.state)

    async def _run_loop(self) -> None:
        try:
            while not self._stop_event.is_set():
                loop = asyncio.get_running_loop()
                loop_time = loop.time()
                if should_refresh_market(
                    self.market,
                    loop_time=loop_time,
                    last_discovery_monotonic=self._last_discovery_monotonic,
                    market_refresh_seconds=self.settings.market_refresh_seconds,
                    loop_interval_seconds=self.settings.loop_interval_seconds,
                ):
                    try:
                        self.market = await self.discovery.find_active_btc_market()
                        self._last_discovery_monotonic = loop_time
                        self.state.last_error = None
                        self._record_event(
                            "market",
                            f"Tracking {self.market.slug}",
                            {"slug": self.market.slug, "question": self.market.question},
                        )
                    except DiscoveryError as exc:
                        self.market = None
                        self.state.last_action = "waiting_for_market"
                        self.state.current_market_slug = None
                        self.state.current_market_question = None
                        self._record_error(str(exc), event_type="market_unavailable")
                        await asyncio.sleep(self.settings.loop_interval_seconds)
                        continue

                try:
                    snapshot = await self.orderbook.get_market_snapshot(self.market)
                    spot_snapshot = await self.spot.get_snapshot()
                    spot_samples = self.spot.recent_samples()
                except ApiError as exc:
                    self.state.last_action = "waiting_for_data"
                    self._record_error(str(exc), event_type="data_error")
                    await asyncio.sleep(self.settings.loop_interval_seconds)
                    continue

                self._log_market_snapshot(snapshot, spot_snapshot.price)
                self._log_polymarket_thresholds(snapshot, spot_snapshot.price)

                fills = self.execution.process_snapshot(snapshot)
                for fill in fills:
                    await self._handle_fill(fill)

                risk_snapshot = self.risk.snapshot(1 if self.position and not self.position.closed else 0)
                if risk_snapshot.blocked:
                    self.state.last_action = f"blocked:{risk_snapshot.reason}"
                elif self.position is None:
                    decision = self.strategy.analyze(snapshot, spot_samples)
                    self._log_strategy_watch(decision, snapshot, spot_snapshot.price)
                    await self._maybe_place_entry(decision, snapshot, spot_snapshot.price)
                elif self.position.filled and not self.position.closed and self.position.exit_order_id is None:
                    exit_decision = self.strategy.exit_decision(self.position, snapshot, spot_samples)
                    if exit_decision is not None:
                        await self._place_exit(exit_decision.reason, exit_decision.price)

                self._mark_unrealized(snapshot)
                self.state.current_market_slug = self.market.slug
                self.state.current_market_question = self.market.question
                self.state.current_spot_price = spot_snapshot.price
                self._refresh_state_snapshot()
                await asyncio.sleep(self.settings.loop_interval_seconds)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self._record_error(f"unexpected_simulator_error:{exc}", event_type="runtime_error")
        finally:
            self.state.running = False
            self._refresh_state_snapshot()

    async def _maybe_place_entry(self, decision: StrategyDecision, snapshot, spot_price: float) -> None:
        if snapshot.market.market_id in self._traded_market_ids:
            self.state.last_action = "skip:already_traded_market"
            return

        signal = decision.signal
        if signal is None:
            self.state.latest_skip_reason = decision.skip_reason
            self.state.last_action = f"skip:{decision.skip_reason or 'no_trade'}"
            if decision.skip_reason in {"dangerous_up_continuation", "dangerous_down_continuation"}:
                if decision.skip_reason != self._last_logged_skip_reason:
                    payload = {
                        "market_id": snapshot.market.market_id,
                        "slug": snapshot.market.slug,
                        "question": snapshot.market.question,
                        "skip_reason": decision.skip_reason,
                        "spot_price": spot_price,
                        "diagnostics": decision.diagnostics,
                    }
                    self.journal.log_skip(payload)
                    self._record_event("skip", f"Skipped: {decision.skip_reason}", payload)
                    self._last_logged_skip_reason = decision.skip_reason
            return

        self._last_logged_skip_reason = None
        size = self.risk.position_size(signal.entry_price, snapshot.market.tick_size, snapshot.market.min_order_size)
        if size <= 0:
            self.state.last_action = "skip:size_zero"
            return

        required_cash = signal.entry_price * size
        available_cash = self.cash_balance - self.reserved_cash
        if required_cash > available_cash:
            size = float(int(available_cash / max(signal.entry_price, snapshot.market.tick_size)))
            if size < snapshot.market.min_order_size:
                self.state.last_action = "skip:insufficient_virtual_cash"
                return
            required_cash = signal.entry_price * size

        self.reserved_cash += required_cash
        intent = OrderIntent(
            token_id=signal.token_id,
            side="BUY",
            price=signal.entry_price,
            size=size,
            post_only=signal.post_only,
            reason=signal.thesis,
        )
        report = await self.execution.place_limit_order(intent)
        self.position = Position.from_signal(snapshot.market.market_id, signal, size, report.order_id)
        self._traded_market_ids.add(snapshot.market.market_id)
        self.state.last_action = f"entry_order:{signal.setup}"
        self.journal.log_signal(signal)
        self.journal.log_order(report)
        self._logger.info(
            "entry_plan setup=%s buy=%s entry=%s target=%s stop=%s current_up=%s current_down=%s size=%.0f spot=%.2f",
            signal.setup,
            signal.buy_label,
            _format_probability(signal.entry_price),
            _format_probability(signal.target_price),
            _format_probability(signal.stop_price),
            _format_probability(snapshot.up.reference_price),
            _format_probability(snapshot.down.reference_price),
            size,
            spot_price,
        )
        self._record_event(
            "order",
            f"Placed virtual BUY order for {signal.buy_label}",
            {
                "order_id": report.order_id,
                "setup": signal.setup,
                "token_id": signal.token_id,
                "entry_price": signal.entry_price,
                "size": size,
                "required_cash": required_cash,
            },
        )

    async def _place_exit(self, reason: str, price: float) -> None:
        if self.position is None:
            return
        intent = OrderIntent(
            token_id=self.position.token_id,
            side="SELL",
            price=price,
            size=self.position.size,
            post_only=False,
            reason=reason,
        )
        report = await self.execution.place_limit_order(intent)
        self.position.exit_order_id = report.order_id
        self.state.last_action = f"exit_order:{reason}"
        self.journal.log_order(report)
        self._logger.info(
            "exit_order reason=%s sell=%s price=%s bought_at=%s size=%.0f",
            reason,
            self.position.label,
            _format_probability(price),
            _format_probability(self.position.entry_price),
            self.position.size,
        )
        self._record_event(
            "order",
            f"Placed virtual SELL order: {reason}",
            {"order_id": report.order_id, "price": price, "size": self.position.size},
        )

    async def _handle_fill(self, fill) -> None:
        self.journal.log_fill(fill)
        if self.position and self.position.entry_order_id == fill.order_id and not self.position.filled:
            self.position.filled = True
            spent_cash = fill.price * fill.size
            self.cash_balance -= spent_cash
            self.reserved_cash = max(0.0, self.reserved_cash - spent_cash)
            self.state.last_action = "entry_filled"
            self._logger.info(
                "entry_filled buy=%s at=%s size=%.0f up=%s down=%s spent=%s",
                self.position.label,
                _format_probability(fill.price),
                fill.size,
                _format_probability(self.market_up_price if hasattr(self, 'market_up_price') else None),
                _format_probability(self.market_down_price if hasattr(self, 'market_down_price') else None),
                _format_currency(spent_cash),
            )
            self._record_event(
                "fill",
                "Entry order filled",
                {"order_id": fill.order_id, "spent_cash": spent_cash, "price": fill.price, "size": fill.size},
            )
            return

        if self.position and self.position.exit_order_id == fill.order_id and not self.position.closed:
            proceeds = fill.price * fill.size
            self.cash_balance += proceeds
            self.position.closed = True
            self.position.realized_pnl = self.position.pnl_at(fill.price)
            self.risk.record_closed_trade(self.position.realized_pnl)
            self.state.trade_count += 1
            if self.position.realized_pnl >= 0:
                self.state.win_count += 1
            else:
                self.state.loss_count += 1
            self.state.realized_pnl += self.position.realized_pnl
            self.state.last_action = "exit_filled"
            success_rate = (self.state.win_count / self.state.trade_count) * 100 if self.state.trade_count else 0.0
            self._logger.info(
                "exit_filled sell=%s at=%s bought_at=%s pnl=%s size=%.0f",
                self.position.label,
                _format_probability(fill.price),
                _format_probability(self.position.entry_price),
                _format_currency(self.position.realized_pnl),
                fill.size,
            )
            self._trade_history.appendleft(
                ClosedTrade(
                    closed_at=_utc_now().isoformat(),
                    market_id=self.position.market_id,
                    market_slug=self.market.slug if self.market else None,
                    label=self.position.label,
                    setup=_extract_setup_from_order_id(self.position.entry_order_id, self._events),
                    size=self.position.size,
                    entry_price=self.position.entry_price,
                    exit_price=fill.price,
                    pnl=self.position.realized_pnl,
                    thesis=self.position.thesis,
                    outcome="win" if self.position.realized_pnl >= 0 else "loss",
                    cash_balance_after=self.cash_balance,
                    reserved_cash_after=self.reserved_cash,
                    success_rate_after=success_rate,
                )
            )
            self.journal.log_close(
                {
                    "order_id": fill.order_id,
                    "market_id": self.position.market_id,
                    "label": self.position.label,
                    "pnl": self.position.realized_pnl,
                }
            )
            self._record_event(
                "close",
                f"Position closed with PnL {self.position.realized_pnl:.4f}",
                {"order_id": fill.order_id, "pnl": self.position.realized_pnl},
            )
            self.position = None

    def _log_market_snapshot(self, snapshot, spot_price: float) -> None:
        up_price = snapshot.up.reference_price
        down_price = snapshot.down.reference_price
        market_state = (snapshot.market.slug, up_price, down_price)
        if market_state == self._last_market_log:
            return

        self._last_market_log = market_state
        self.market_up_price = up_price
        self.market_down_price = down_price
        self._logger.info(
            "market_monitor slug=%s up=%s down=%s spot=%.2f",
            snapshot.market.slug,
            _format_probability(up_price),
            _format_probability(down_price),
            spot_price,
        )

    def _log_polymarket_thresholds(self, snapshot, spot_price: float) -> None:
        if self.position is None or self.position.closed:
            return

        state = snapshot.state_for(self.position.label)
        best_ask = state.book.best_ask
        best_bid = state.book.best_bid

        if not self.position.filled and best_ask is not None and best_ask <= self.position.entry_price:
            log_key = (snapshot.market.slug, self.position.label, "entry_hit")
            if log_key != self._last_threshold_log:
                self._last_threshold_log = log_key
                self._logger.info(
                    "polymarket_entry_hit market=%s buy=%s ask=%s entry=%s bid=%s up=%s down=%s spot=%.2f",
                    snapshot.market.slug,
                    self.position.label,
                    _format_probability(best_ask),
                    _format_probability(self.position.entry_price),
                    _format_probability(best_bid),
                    _format_probability(snapshot.up.reference_price),
                    _format_probability(snapshot.down.reference_price),
                    spot_price,
                )
            return

        if self.position.filled and best_bid is not None and best_bid >= self.position.target_price:
            log_key = (snapshot.market.slug, self.position.label, "target_hit")
            if log_key != self._last_threshold_log:
                self._last_threshold_log = log_key
                self._logger.info(
                    "polymarket_target_hit market=%s sell=%s bid=%s target=%s bought_at=%s up=%s down=%s spot=%.2f",
                    snapshot.market.slug,
                    self.position.label,
                    _format_probability(best_bid),
                    _format_probability(self.position.target_price),
                    _format_probability(self.position.entry_price),
                    _format_probability(snapshot.up.reference_price),
                    _format_probability(snapshot.down.reference_price),
                    spot_price,
                )
            return

        if self.position.filled and best_bid is not None and best_bid <= self.position.stop_price:
            log_key = (snapshot.market.slug, self.position.label, "stop_hit")
            if log_key != self._last_threshold_log:
                self._last_threshold_log = log_key
                self._logger.info(
                    "polymarket_stop_hit market=%s sell=%s bid=%s stop=%s bought_at=%s up=%s down=%s spot=%.2f",
                    snapshot.market.slug,
                    self.position.label,
                    _format_probability(best_bid),
                    _format_probability(self.position.stop_price),
                    _format_probability(self.position.entry_price),
                    _format_probability(snapshot.up.reference_price),
                    _format_probability(snapshot.down.reference_price),
                    spot_price,
                )

    def _log_strategy_watch(self, decision: StrategyDecision, snapshot, spot_price: float) -> None:
        diagnostics = decision.diagnostics or {}
        up_price = diagnostics.get("up_price")
        down_price = diagnostics.get("down_price")
        skip_reason = decision.skip_reason
        signal_setup = decision.signal.setup if decision.signal is not None else None

        is_stretched = any(
            price is not None and float(price) >= self.settings.strategy.stretch_threshold
            for price in (up_price, down_price)
        )
        if not is_stretched and signal_setup is None and skip_reason not in {
            "dangerous_up_continuation",
            "dangerous_down_continuation",
            "up_not_slowed",
            "down_not_slowed",
        }:
            return

        log_key = (snapshot.market.slug, signal_setup or skip_reason)
        if log_key == self._last_strategy_log:
            return
        self._last_strategy_log = log_key

        self._logger.info(
            "spike_watch market=%s reason=%s setup=%s up=%s down=%s spot_move=%.1f slowed_up=%s slowed_down=%s dangerous_up=%s dangerous_down=%s spot=%.2f",
            snapshot.market.slug,
            skip_reason or "signal_ready",
            signal_setup or "-",
            _format_probability(up_price if isinstance(up_price, (int, float)) else None),
            _format_probability(down_price if isinstance(down_price, (int, float)) else None),
            float(diagnostics.get("long_return_bps") or 0.0),
            bool(diagnostics.get("up_move_slowed")),
            bool(diagnostics.get("down_move_slowed")),
            bool(diagnostics.get("dangerous_up_continuation")),
            bool(diagnostics.get("dangerous_down_continuation")),
            spot_price,
        )

    def _mark_unrealized(self, snapshot) -> None:
        if self.position and self.position.filled and not self.position.closed:
            state = snapshot.state_for(self.position.label)
            current_price = state.reference_price or self.position.entry_price
            self.state.unrealized_pnl = self.position.pnl_at(current_price)
        else:
            self.state.unrealized_pnl = 0.0

    def _refresh_state_snapshot(self) -> None:
        position_value = 0.0
        open_position: dict[str, Any] | None = None
        if self.position and self.position.filled and not self.position.closed:
            mark_price = self.position.entry_price + (self.state.unrealized_pnl / max(self.position.size, 1.0))
            position_value = mark_price * self.position.size
            open_position = {
                "label": self.position.label,
                "token_id": self.position.token_id,
                "size": self.position.size,
                "entry_price": self.position.entry_price,
                "target_price": self.position.target_price,
                "stop_price": self.position.stop_price,
                "thesis": self.position.thesis,
                "unrealized_pnl": self.state.unrealized_pnl,
            }
        elif self.position and not self.position.filled:
            open_position = {
                "label": self.position.label,
                "token_id": self.position.token_id,
                "size": self.position.size,
                "entry_price": self.position.entry_price,
                "target_price": self.position.target_price,
                "stop_price": self.position.stop_price,
                "thesis": self.position.thesis,
                "status": "pending_entry",
            }

        self.state.cash_balance = self.cash_balance
        self.state.reserved_cash = self.reserved_cash
        self.state.equity = self.cash_balance + self.reserved_cash + position_value
        self.state.open_position = open_position
        self.state.open_orders = list(self.execution._orders.values()) if isinstance(self.execution, PaperExecutionEngine) else []
        self._append_equity_point()
        self.state.equity_curve = [asdict(point) for point in self._equity_curve]
        self.state.trade_history = [asdict(trade) for trade in self._trade_history]
        self.state.recent_events = [asdict(event) for event in reversed(self._events)]

    def _record_event(self, event_type: str, message: str, payload: dict[str, Any] | None = None) -> None:
        self._events.append(
            SimulationEvent(
                timestamp=_utc_now().isoformat(),
                type=event_type,
                message=message,
                payload=payload or {},
            )
        )

    def _record_error(self, message: str, *, event_type: str = "error") -> None:
        self.state.last_error = message
        if message == self._last_error_message:
            return
        self._last_error_message = message
        self._record_event(event_type, message)

    def _append_equity_point(self) -> None:
        timestamp = _utc_now().isoformat()
        latest_point = self._equity_curve[-1] if self._equity_curve else None
        if latest_point and abs(latest_point.equity - self.state.equity) < 1e-9:
            # Refresh the last timestamp without duplicating a flat point every loop.
            latest_point.timestamp = timestamp
            latest_point.cash_balance = self.state.cash_balance
            latest_point.realized_pnl = self.state.realized_pnl
            latest_point.unrealized_pnl = self.state.unrealized_pnl
            return
        self._equity_curve.append(
            EquityPoint(
                timestamp=timestamp,
                equity=self.state.equity,
                cash_balance=self.state.cash_balance,
                realized_pnl=self.state.realized_pnl,
                unrealized_pnl=self.state.unrealized_pnl,
            )
        )


def _risk_settings_with_bankroll(settings: RiskSettings, bankroll: float) -> RiskSettings:
    return replace(settings, bankroll_usd=bankroll)


def _extract_setup_from_order_id(order_id: str, events: deque[SimulationEvent]) -> str | None:
    for event in reversed(events):
        payload = event.payload or {}
        if payload.get("order_id") == order_id and payload.get("setup"):
            return str(payload["setup"])
    return None


def _format_probability(value: float | None) -> str:
    if value is None:
        return "-"
    return f"{value * 100:.1f}%"


def _format_currency(value: float | None) -> str:
    if value is None:
        return "-"
    return f"${value:,.2f}"


class SimulatorManager:
    def __init__(self, settings: BotSettings, journal: TradeJournal) -> None:
        self.settings = settings
        self.journal = journal
        self._session: SimulationSession | None = None
        self._lock = asyncio.Lock()

    async def start(self, bankroll: float) -> dict[str, Any]:
        async with self._lock:
            if self._session is not None:
                await self._session.close()
            self._session = SimulationSession(self.settings, self.journal, bankroll)
            await self._session.start()
            return await self._session.snapshot()

    async def stop(self) -> dict[str, Any]:
        async with self._lock:
            if self._session is None:
                return asdict(SimulationState())
            await self._session.stop()
            snapshot = await self._session.snapshot()
            return snapshot

    async def state(self) -> dict[str, Any]:
        session = self._session
        if session is None:
            return asdict(SimulationState())
        return await session.snapshot()

    async def close(self) -> None:
        async with self._lock:
            if self._session is not None:
                await self._session.close()
                self._session = None
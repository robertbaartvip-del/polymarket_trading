from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Sequence

from .config import ApiSettings, GuardSettings
from .http import AsyncJsonClient
from .models import (
    EntryGateResult,
    InfrastructureStatus,
    MarketSnapshot,
    OrderBookSnapshot,
    TokenLabel,
    TradeSignal,
    utc_now,
)
from .orderbook import PolymarketOrderBookClient


@dataclass(slots=True)
class GeoblockStatus:
    allowed: bool
    checked_at: datetime
    raw: dict[str, Any]


class MarketStreamWatcher:
    def __init__(self, orderbook: PolymarketOrderBookClient) -> None:
        self._orderbook = orderbook
        self._task: asyncio.Task[None] | None = None
        self._token_ids: tuple[str, ...] = ()
        self._stop_event = asyncio.Event()
        self._last_message_at: datetime | None = None
        self._disconnects = 0
        self._errors = 0

    async def start(self, token_ids: Sequence[str]) -> None:
        desired = tuple(token_ids)
        if desired == self._token_ids and self._task is not None and not self._task.done():
            return

        await self.stop()
        self._token_ids = desired
        self._stop_event = asyncio.Event()
        self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        self._stop_event.set()
        task = self._task
        self._task = None
        self._token_ids = ()
        if task is None:
            return
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

    def is_healthy(self, max_staleness_seconds: float) -> bool:
        if self._last_message_at is None:
            return False
        return (utc_now() - self._last_message_at).total_seconds() <= max_staleness_seconds

    def status(self) -> dict[str, Any]:
        return {
            "token_ids": list(self._token_ids),
            "last_message_at": self._last_message_at.isoformat() if self._last_message_at else None,
            "disconnects": self._disconnects,
            "errors": self._errors,
        }

    async def _run(self) -> None:
        while not self._stop_event.is_set() and self._token_ids:
            try:
                async for _message in self._orderbook.stream_market_updates(self._token_ids):
                    self._last_message_at = utc_now()
                    if self._stop_event.is_set():
                        return
            except asyncio.CancelledError:
                raise
            except Exception:
                self._errors += 1
                await asyncio.sleep(1.0)
            finally:
                self._disconnects += 1


class OperationalGuard:
    def __init__(self, api_settings: ApiSettings, settings: GuardSettings) -> None:
        self.settings = settings
        self._client = AsyncJsonClient(
            base_url=api_settings.polymarket_base_url,
            timeout_seconds=api_settings.timeout_seconds,
            retry_attempts=api_settings.retry_attempts,
            retry_backoff_seconds=api_settings.retry_backoff_seconds,
        )
        self._cached_geoblock: GeoblockStatus | None = None

    async def close(self) -> None:
        await self._client.close()

    async def get_geoblock_status(self, *, force_refresh: bool = False) -> GeoblockStatus:
        if not self.settings.enable_geoblock_check:
            return GeoblockStatus(allowed=True, checked_at=utc_now(), raw={"enabled": False})

        if (
            not force_refresh
            and self._cached_geoblock is not None
            and utc_now() - self._cached_geoblock.checked_at < timedelta(minutes=5)
        ):
            return self._cached_geoblock

        raw = await self._client.get("/api/geoblock")
        payload = raw if isinstance(raw, dict) else {"value": raw}
        blocked = bool(
            payload.get("blocked")
            or payload.get("isBlocked")
            or payload.get("restricted")
            or payload.get("is_restricted")
        )
        self._cached_geoblock = GeoblockStatus(
            allowed=not blocked,
            checked_at=utc_now(),
            raw=payload,
        )
        return self._cached_geoblock

    async def evaluate_infrastructure(
        self,
        snapshot: MarketSnapshot,
        *,
        market_stream: MarketStreamWatcher | None,
        ack_latency_ms: float | None,
        cancel_latency_ms: float | None,
        exchange_state_aligned: bool,
    ) -> InfrastructureStatus:
        geoblock = await self.get_geoblock_status()
        latest_book_timestamp = max(snapshot.up.book.timestamp, snapshot.down.book.timestamp)
        now = datetime.now(timezone.utc)
        book_staleness_seconds = max(0.0, (now - latest_book_timestamp).total_seconds())
        clock_skew_seconds = abs((snapshot.captured_at - latest_book_timestamp).total_seconds())

        reasons: list[str] = []
        market_ws_healthy = market_stream.is_healthy(self.settings.max_book_staleness_seconds) if market_stream else False
        if not geoblock.allowed:
            reasons.append("geoblock_blocked")
        if not market_ws_healthy:
            reasons.append("market_ws_stale")
        if book_staleness_seconds > self.settings.max_book_staleness_seconds:
            reasons.append("book_stale")
        if clock_skew_seconds > self.settings.max_clock_skew_seconds:
            reasons.append("clock_skew")
        if ack_latency_ms is not None and ack_latency_ms > self.settings.max_ack_latency_ms:
            reasons.append("ack_latency_high")
        if cancel_latency_ms is not None and cancel_latency_ms > self.settings.max_cancel_latency_ms:
            reasons.append("cancel_latency_high")
        if not exchange_state_aligned:
            reasons.append("exchange_state_mismatch")

        return InfrastructureStatus(
            geoblock_ok=geoblock.allowed,
            market_ws_healthy=market_ws_healthy,
            clock_skew_seconds=clock_skew_seconds,
            book_staleness_seconds=book_staleness_seconds,
            ack_latency_ms=ack_latency_ms,
            cancel_latency_ms=cancel_latency_ms,
            exchange_state_aligned=exchange_state_aligned,
            reasons=tuple(reasons),
        )

    def evaluate_entry(
        self,
        snapshot: MarketSnapshot,
        signal: TradeSignal,
        *,
        size: float,
        min_signal_confidence: float,
        infrastructure: InfrastructureStatus,
        has_open_order: bool,
    ) -> EntryGateResult:
        state = snapshot.state_for(signal.buy_label)
        spread = state.book.spread
        top_depth = state.book.top_book_depth
        slippage_bps = estimate_top_book_slippage_bps(state.book, size, signal.entry_price)
        midpoint_drift_bps = estimate_midpoint_drift_bps(state.book, state.recent_price)
        seconds_to_expiry = snapshot.market.seconds_to_expiry
        expiry_cutoff = _expiry_cutoff(snapshot)

        reasons: list[str] = []
        if not snapshot.market.accepting_orders:
            reasons.append("market_not_accepting_orders")
        if not snapshot.market.up_token_id or not snapshot.market.down_token_id:
            reasons.append("token_ids_missing")
        if snapshot.market.up_token_id == snapshot.market.down_token_id:
            reasons.append("token_ids_not_distinct")
        if seconds_to_expiry is None or seconds_to_expiry < self.settings.min_seconds_to_expiry:
            reasons.append("near_market_close")
        if signal.expires_at > expiry_cutoff:
            reasons.append("signal_expiry_too_late")
        if signal.confidence < min_signal_confidence:
            reasons.append("signal_confidence_too_low")
        if spread is None or spread > self.settings.max_spread:
            reasons.append("spread_too_wide")
        if top_depth < self.settings.min_top_book_depth:
            reasons.append("insufficient_top_depth")
        if abs(state.book.top_book_imbalance) > self.settings.max_top_book_imbalance:
            reasons.append("orderbook_imbalance_too_high")
        if slippage_bps > self.settings.max_slippage_bps:
            reasons.append("slippage_too_high")
        if midpoint_drift_bps > self.settings.max_midpoint_drift_bps:
            reasons.append("midpoint_unstable")
        if infrastructure.degraded and not self.settings.skip_infrastructure_checks:
            reasons.append("infrastructure_degraded")
        if has_open_order:
            reasons.append("existing_open_order")

        return EntryGateResult(
            allowed=not reasons,
            reason=reasons[0] if reasons else None,
            details={
                "spread": spread,
                "top_depth": top_depth,
                "slippage_bps": slippage_bps,
                "midpoint_drift_bps": midpoint_drift_bps,
                "seconds_to_expiry": seconds_to_expiry,
                "infrastructure_reasons": list(infrastructure.reasons),
                "has_open_order": has_open_order,
            },
        )

    def evaluate_momentum_entry(
        self,
        snapshot: MarketSnapshot,
        *,
        buy_label: TokenLabel,
        entry_price: float,
        size: float,
        infrastructure: InfrastructureStatus,
        has_open_order: bool,
        min_seconds_to_expiry: int,
        ignore_spread: bool = False,
    ) -> EntryGateResult:
        """Entry gates for momentum strategy (no synthetic signal expiry/confidence checks)."""
        state = snapshot.state_for(buy_label)
        spread = state.book.spread
        top_depth = state.book.top_book_depth
        slippage_bps = estimate_top_book_slippage_bps(state.book, size, entry_price)
        midpoint_drift_bps = estimate_midpoint_drift_bps(state.book, state.recent_price)
        seconds_to_expiry = snapshot.market.seconds_to_expiry

        reasons: list[str] = []
        if not snapshot.market.accepting_orders:
            reasons.append("market_not_accepting_orders")
        if not snapshot.market.up_token_id or not snapshot.market.down_token_id:
            reasons.append("token_ids_missing")
        if snapshot.market.up_token_id == snapshot.market.down_token_id:
            reasons.append("token_ids_not_distinct")
        if seconds_to_expiry is None or seconds_to_expiry < min_seconds_to_expiry:
            reasons.append("near_market_close")
        if not ignore_spread and (spread is None or spread > self.settings.max_spread):
            reasons.append("spread_too_wide")
        if top_depth < self.settings.min_top_book_depth:
            reasons.append("insufficient_top_depth")
        if abs(state.book.top_book_imbalance) > self.settings.max_top_book_imbalance:
            reasons.append("orderbook_imbalance_too_high")
        if slippage_bps > self.settings.max_slippage_bps:
            reasons.append("slippage_too_high")
        if midpoint_drift_bps > self.settings.max_midpoint_drift_bps:
            reasons.append("midpoint_unstable")
        if infrastructure.degraded and not self.settings.skip_infrastructure_checks:
            reasons.append("infrastructure_degraded")
        if has_open_order:
            reasons.append("existing_open_order")

        return EntryGateResult(
            allowed=not reasons,
            reason=reasons[0] if reasons else None,
            details={
                "spread": spread,
                "top_depth": top_depth,
                "slippage_bps": slippage_bps,
                "midpoint_drift_bps": midpoint_drift_bps,
                "seconds_to_expiry": seconds_to_expiry,
                "infrastructure_reasons": list(infrastructure.reasons),
                "has_open_order": has_open_order,
            },
        )


def estimate_top_book_slippage_bps(book: OrderBookSnapshot, size: float, reference_price: float) -> float:
    if size <= 0 or reference_price <= 0:
        return 0.0
    if book.best_ask_size <= 0:
        return float("inf")
    utilization = min(size / book.best_ask_size, 5.0)
    half_spread = (book.spread or 0.0) / 2.0
    slippage = half_spread * utilization
    return (slippage / reference_price) * 10000.0


def estimate_midpoint_drift_bps(book: OrderBookSnapshot, recent_price: float | None) -> float:
    midpoint = book.midpoint
    if midpoint is None or recent_price is None or recent_price <= 0:
        return 0.0
    return abs(midpoint - recent_price) / recent_price * 10000.0


def _expiry_cutoff(snapshot: MarketSnapshot) -> datetime:
    if snapshot.market.end_time is None:
        return snapshot.captured_at + timedelta(minutes=1)
    return snapshot.market.end_time - timedelta(seconds=60)
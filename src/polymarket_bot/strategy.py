from __future__ import annotations

from collections.abc import Sequence

from .config import StrategySettings
from .models import ExitDecision, MarketSnapshot, Position, SpotTick, StrategyDecision, TradeSignal, expiry_from_seconds


class ContrarianStrategy:
    def __init__(self, settings: StrategySettings) -> None:
        self.settings = settings

    def analyze(
        self,
        snapshot: MarketSnapshot,
        spot_samples: Sequence[SpotTick],
    ) -> StrategyDecision:
        up_price = snapshot.up.reference_price
        down_price = snapshot.down.reference_price
        if up_price is None or down_price is None:
            return StrategyDecision(signal=None, skip_reason="missing_market_prices")

        if (
            not self.settings.trade_every_market
            and self._is_avoid_zone(up_price)
            and self._is_avoid_zone(down_price)
        ):
            return StrategyDecision(signal=None, skip_reason="middle_zone")

        spot_metrics = _spot_metrics(spot_samples, self.settings)
        if spot_metrics is None:
            return StrategyDecision(signal=None, skip_reason="insufficient_spot_samples")

        fade_up_signal, fade_up_reason = self._maybe_fade_up(snapshot, up_price, down_price, spot_metrics)
        if fade_up_signal is not None:
            return StrategyDecision(signal=fade_up_signal, skip_reason=None, diagnostics=fade_up_signal.diagnostics)

        fade_down_signal, fade_down_reason = self._maybe_fade_down(snapshot, up_price, down_price, spot_metrics)
        if fade_down_signal is not None:
            return StrategyDecision(signal=fade_down_signal, skip_reason=None, diagnostics=fade_down_signal.diagnostics)

        if self.settings.trade_every_market:
            coverage_signal = self._market_coverage_signal(snapshot, up_price, down_price)
            if coverage_signal is not None:
                return StrategyDecision(signal=coverage_signal, skip_reason=None, diagnostics=coverage_signal.diagnostics)

        skip_reason = _select_skip_reason(fade_up_reason, fade_down_reason, spot_metrics)
        return StrategyDecision(signal=None, skip_reason=skip_reason, diagnostics=dict(spot_metrics))

    def generate_signal(
        self,
        snapshot: MarketSnapshot,
        spot_samples: Sequence[SpotTick],
    ) -> TradeSignal | None:
        return self.analyze(snapshot, spot_samples).signal

    def exit_decision(
        self,
        position: Position,
        snapshot: MarketSnapshot,
        spot_samples: Sequence[SpotTick],
    ) -> ExitDecision | None:
        state = snapshot.state_for(position.label)
        current_price = state.reference_price
        if current_price is None:
            return None

        if current_price >= position.target_price:
            return ExitDecision(side="SELL", price=position.target_price, post_only=False, reason="target_reached")

        if current_price <= position.stop_price:
            sell_price = state.book.best_bid or current_price
            return ExitDecision(side="SELL", price=sell_price, post_only=False, reason="hard_invalidation")

        if position.is_expired(snapshot.captured_at):
            sell_price = state.book.best_bid or current_price
            return ExitDecision(side="SELL", price=sell_price, post_only=False, reason="time_exit")

        spot_metrics = _spot_metrics(spot_samples)
        if spot_metrics is None:
            return None

        if position.label == "DOWN" and spot_metrics["long_return_bps"] > self.settings.spot_move_threshold_bps:
            sell_price = state.book.best_bid or current_price
            return ExitDecision(side="SELL", price=sell_price, post_only=False, reason="spot_reconfirmed_up")

        if position.label == "UP" and spot_metrics["long_return_bps"] < -self.settings.spot_move_threshold_bps:
            sell_price = state.book.best_bid or current_price
            return ExitDecision(side="SELL", price=sell_price, post_only=False, reason="spot_reconfirmed_down")

        return None

    def _maybe_fade_up(
        self,
        snapshot: MarketSnapshot,
        up_price: float,
        down_price: float,
        spot_metrics: dict[str, float | bool],
    ) -> tuple[TradeSignal | None, str | None]:
        if up_price < self.settings.stretch_threshold or self._is_avoid_zone(up_price):
            return None, "up_not_extreme"

        if spot_metrics["long_return_bps"] < self.settings.spot_move_threshold_bps:
            return None, "no_up_impulse"

        if spot_metrics["dangerous_up_continuation"]:
            return None, "dangerous_up_continuation"

        # Do not fade the first impulse. The move must have already peaked and started losing force.
        if not spot_metrics["up_move_slowed"]:
            return None, "up_not_slowed"

        entry_price = _entry_price(
            configured_price=self.settings.entry_limit_price,
            best_bid=snapshot.down.book.best_bid,
            best_ask=snapshot.down.book.best_ask,
            tick_size=snapshot.market.tick_size,
        )
        if entry_price is None:
            return None, "no_down_limit_price"

        target_price = _target_price(
            entry_price=entry_price,
            stretch=up_price,
            settings=self.settings,
        )
        if target_price is None or target_price <= entry_price:
            return None, "invalid_down_target_price"

        take_profit = target_price - entry_price
        stop_price = max(entry_price - max(self.settings.invalidation_buffer, take_profit * 0.6), snapshot.down.book.tick_size)
        expected_edge = target_price - entry_price
        estimated_cost = _cost_estimate(snapshot.down.book.spread, self.settings)
        if expected_edge <= estimated_cost + self.settings.expected_edge_buffer:
            return None, "down_edge_too_small"

        confidence = min(0.99, 0.5 + (up_price - self.settings.stretch_threshold) * 1.5)
        diagnostics = {
            "up_price": up_price,
            "down_price": down_price,
            **spot_metrics,
        }
        return (
            TradeSignal(
                buy_label="DOWN",
                token_id=snapshot.down.token_id,
                setup="overreaction_spike",
                entry_price=entry_price,
                target_price=target_price,
                stop_price=stop_price,
                expected_edge=expected_edge,
                estimated_cost=estimated_cost,
                confidence=confidence,
                thesis="BTC pumped first, then momentum slowed while UP stayed overpriced",
                invalidate_on_spot_breakout=True,
                post_only=self.settings.post_only_entries,
                expires_at=expiry_from_seconds(self.settings.max_hold_seconds),
                diagnostics=diagnostics,
            ),
            None,
        )

    def _maybe_fade_down(
        self,
        snapshot: MarketSnapshot,
        up_price: float,
        down_price: float,
        spot_metrics: dict[str, float | bool],
    ) -> tuple[TradeSignal | None, str | None]:
        if down_price < self.settings.stretch_threshold or self._is_avoid_zone(down_price):
            return None, "down_not_extreme"

        if spot_metrics["long_return_bps"] > -self.settings.spot_move_threshold_bps:
            return None, "no_down_impulse"

        if spot_metrics["dangerous_down_continuation"]:
            return None, "dangerous_down_continuation"

        # Symmetric rule for dump fades: wait for the flush to stop extending first.
        if not spot_metrics["down_move_slowed"]:
            return None, "down_not_slowed"

        entry_price = _entry_price(
            configured_price=self.settings.entry_limit_price,
            best_bid=snapshot.up.book.best_bid,
            best_ask=snapshot.up.book.best_ask,
            tick_size=snapshot.market.tick_size,
        )
        if entry_price is None:
            return None, "no_up_limit_price"

        target_price = _target_price(
            entry_price=entry_price,
            stretch=down_price,
            settings=self.settings,
        )
        if target_price is None or target_price <= entry_price:
            return None, "invalid_up_target_price"

        take_profit = target_price - entry_price
        stop_price = max(entry_price - max(self.settings.invalidation_buffer, take_profit * 0.6), snapshot.up.book.tick_size)
        expected_edge = target_price - entry_price
        estimated_cost = _cost_estimate(snapshot.up.book.spread, self.settings)
        if expected_edge <= estimated_cost + self.settings.expected_edge_buffer:
            return None, "up_edge_too_small"

        confidence = min(0.99, 0.5 + (down_price - self.settings.stretch_threshold) * 1.5)
        diagnostics = {
            "up_price": up_price,
            "down_price": down_price,
            **spot_metrics,
        }
        return (
            TradeSignal(
                buy_label="UP",
                token_id=snapshot.up.token_id,
                setup="panic_flush",
                entry_price=entry_price,
                target_price=target_price,
                stop_price=stop_price,
                expected_edge=expected_edge,
                estimated_cost=estimated_cost,
                confidence=confidence,
                thesis="BTC dumped first, then selling slowed while DOWN stayed overpriced",
                invalidate_on_spot_breakout=True,
                post_only=self.settings.post_only_entries,
                expires_at=expiry_from_seconds(self.settings.max_hold_seconds),
                diagnostics=diagnostics,
            ),
            None,
        )

    def _is_avoid_zone(self, price: float) -> bool:
        return self.settings.avoid_zone_low <= price <= self.settings.avoid_zone_high

    def _market_coverage_signal(
        self,
        snapshot: MarketSnapshot,
        up_price: float,
        down_price: float,
    ) -> TradeSignal | None:
        buy_label = "UP" if up_price >= down_price else "DOWN"
        state = snapshot.state_for(buy_label)
        entry_price = _entry_price(
            configured_price=self.settings.entry_limit_price,
            best_bid=state.book.best_bid,
            best_ask=state.book.best_ask,
            tick_size=snapshot.market.tick_size,
        )
        if entry_price is None:
            return None

        target_price = _target_price(
            entry_price=entry_price,
            stretch=max(up_price, down_price),
            settings=self.settings,
        )
        if target_price is None or target_price <= entry_price:
            return None

        expected_edge = target_price - entry_price
        estimated_cost = _cost_estimate(state.book.spread, self.settings)
        stop_price = max(
            entry_price - max(self.settings.invalidation_buffer, expected_edge * 0.6),
            state.book.tick_size,
        )
        diagnostics = {
            "up_price": up_price,
            "down_price": down_price,
            "coverage_mode": True,
        }
        return TradeSignal(
            buy_label=buy_label,
            token_id=state.token_id,
            setup="market_coverage",
            entry_price=entry_price,
            target_price=target_price,
            stop_price=stop_price,
            expected_edge=expected_edge,
            estimated_cost=estimated_cost,
            confidence=max(up_price, down_price),
            thesis="Coverage mode posts one momentum-style limit order for every 5-minute market",
            invalidate_on_spot_breakout=False,
            post_only=self.settings.post_only_entries,
            expires_at=expiry_from_seconds(self.settings.max_hold_seconds),
            diagnostics=diagnostics,
        )


def _passive_buy_price(best_bid: float | None, best_ask: float | None, tick_size: float) -> float | None:
    if best_bid is None and best_ask is None:
        return None
    if best_bid is None:
        return max(best_ask - tick_size, tick_size)
    if best_ask is None:
        return best_bid
    candidate = best_bid + tick_size
    if candidate >= best_ask:
        candidate = best_bid
    return round(max(candidate, tick_size), 6)


def _entry_price(
    configured_price: float | None,
    best_bid: float | None,
    best_ask: float | None,
    tick_size: float,
) -> float | None:
    if configured_price is not None:
        return _normalize_limit_price(configured_price, tick_size)
    return _passive_buy_price(best_bid, best_ask, tick_size)


def _target_move(stretch: float, minimum: float, maximum: float) -> float:
    emotional_gap = abs(stretch - 0.5)
    captured = emotional_gap * 0.55
    return max(minimum, min(maximum, captured))


def _target_price(entry_price: float, stretch: float, settings: StrategySettings) -> float | None:
    if settings.exit_limit_price is not None:
        return _normalize_limit_price(settings.exit_limit_price, 0.01)
    take_profit = _target_move(
        stretch=stretch,
        minimum=settings.min_take_profit,
        maximum=settings.max_take_profit,
    )
    return min(entry_price + take_profit, 0.99)


def _normalize_limit_price(price: float, tick_size: float) -> float:
    return round(min(max(price, tick_size), 0.99), 6)


def _cost_estimate(spread: float | None, settings: StrategySettings) -> float:
    half_spread = (spread or 0.0) / 2.0
    fee_component = (settings.estimated_maker_fee_bps + settings.estimated_taker_fee_bps) / 10000.0
    slippage_component = settings.estimated_slippage_bps / 10000.0
    return half_spread + fee_component + slippage_component


def _spot_metrics(samples: Sequence[SpotTick], settings: StrategySettings) -> dict[str, float | bool] | None:
    if len(samples) < 5:
        return None

    latest = samples[-1]
    long_window = list(samples[-20:]) if len(samples) >= 20 else list(samples)
    short_window = list(samples[-3:])
    prior_window = list(long_window[:-2]) if len(long_window) >= 5 else list(long_window[:-1])
    first_long = long_window[0].price
    first_short = short_window[0].price
    latest_price = latest.price
    high = max(sample.price for sample in long_window)
    low = min(sample.price for sample in long_window)
    peak_index = max(range(len(long_window)), key=lambda index: long_window[index].price)
    trough_index = min(range(len(long_window)), key=lambda index: long_window[index].price)
    prior_high = max((sample.price for sample in prior_window), default=high)
    prior_low = min((sample.price for sample in prior_window), default=low)
    peak_time = long_window[peak_index].timestamp
    trough_time = long_window[trough_index].timestamp
    dwell_after_peak_seconds = max(0.0, (latest.timestamp - peak_time).total_seconds())
    dwell_after_trough_seconds = max(0.0, (latest.timestamp - trough_time).total_seconds())
    recent_range_bps = _return_bps(min(sample.price for sample in short_window), max(sample.price for sample in short_window))
    full_range_bps = _return_bps(low, high)

    long_return_bps = _return_bps(first_long, latest_price)
    short_return_bps = _return_bps(first_short, latest_price)
    retrace_from_high_bps = _return_bps(high, latest_price) * -1.0
    rebound_from_low_bps = _return_bps(low, latest_price)
    short_body_ratio = abs(short_return_bps) / max(abs(long_return_bps), 0.0001)
    breakout_extension_bps = max(0.0, _return_bps(prior_high, latest_price)) if prior_high else 0.0
    breakdown_extension_bps = max(0.0, _return_bps(latest_price, prior_low)) if prior_low else 0.0
    up_move_slowed = (
        long_return_bps >= 0
        and peak_index < len(long_window) - 1
        and latest_price <= high
        and dwell_after_peak_seconds >= settings.min_impulse_dwell_seconds
        and high >= prior_high
        and (
            retrace_from_high_bps >= _minimum_retrace_threshold(long_return_bps, settings)
            or short_body_ratio <= settings.slowdown_body_ratio
            or recent_range_bps <= max(full_range_bps * 0.4, 1.0)
        )
    )
    down_move_slowed = (
        long_return_bps <= 0
        and trough_index < len(long_window) - 1
        and latest_price >= low
        and dwell_after_trough_seconds >= settings.min_impulse_dwell_seconds
        and low <= prior_low
        and (
            rebound_from_low_bps >= _minimum_retrace_threshold(abs(long_return_bps), settings)
            or short_body_ratio <= settings.slowdown_body_ratio
            or recent_range_bps <= max(full_range_bps * 0.4, 1.0)
        )
    )
    dangerous_up_continuation = (
        long_return_bps >= settings.spot_move_threshold_bps
        and latest_price >= prior_high
        and breakout_extension_bps >= settings.dangerous_continuation_bps
        and short_return_bps > 0
        and short_body_ratio >= settings.slowdown_body_ratio
    )
    dangerous_down_continuation = (
        long_return_bps <= -settings.spot_move_threshold_bps
        and latest_price <= prior_low
        and breakdown_extension_bps >= settings.dangerous_continuation_bps
        and short_return_bps < 0
        and short_body_ratio >= settings.slowdown_body_ratio
    )

    return {
        "long_return_bps": long_return_bps,
        "short_return_bps": short_return_bps,
        "retrace_from_high_bps": retrace_from_high_bps,
        "rebound_from_low_bps": rebound_from_low_bps,
        "up_move_slowed": up_move_slowed,
        "down_move_slowed": down_move_slowed,
        "dwell_after_peak_seconds": dwell_after_peak_seconds,
        "dwell_after_trough_seconds": dwell_after_trough_seconds,
        "short_body_ratio": short_body_ratio,
        "breakout_extension_bps": breakout_extension_bps,
        "breakdown_extension_bps": breakdown_extension_bps,
        "dangerous_up_continuation": dangerous_up_continuation,
        "dangerous_down_continuation": dangerous_down_continuation,
        "recent_range_bps": recent_range_bps,
        "full_range_bps": full_range_bps,
    }


def _return_bps(start: float, end: float) -> float:
    if start == 0:
        return 0.0
    return ((end - start) / start) * 10000.0


def _minimum_retrace_threshold(move_bps: float, settings: StrategySettings) -> float:
    return max(settings.spot_retrace_threshold_bps, move_bps * 0.2)


def _select_skip_reason(
    fade_up_reason: str | None,
    fade_down_reason: str | None,
    spot_metrics: dict[str, float | bool],
) -> str:
    priority = [
        "dangerous_up_continuation",
        "dangerous_down_continuation",
        "up_not_slowed",
        "down_not_slowed",
    ]
    reasons = [reason for reason in (fade_up_reason, fade_down_reason) if reason]
    for candidate in priority:
        if candidate in reasons:
            return candidate
    if spot_metrics.get("dangerous_up_continuation"):
        return "dangerous_up_continuation"
    if spot_metrics.get("dangerous_down_continuation"):
        return "dangerous_down_continuation"
    return reasons[0] if reasons else "no_trade"

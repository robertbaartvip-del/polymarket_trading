from __future__ import annotations

import asyncio
import math
import os
import time
import uuid
from datetime import timedelta
from pathlib import Path

from .clients.spot_coinbase import CoinbaseSpotClient
from .config import BotSettings, load_settings
from .controls import MarketStreamWatcher, OperationalGuard
from .execution import PaperExecutionEngine, build_execution_engine
from .exceptions import ApiError, ExecutionError
from .logger import TradeJournal, configure_logging
from .market_discovery import GammaMarketDiscovery, should_refresh_market
from .models import (
    ExecutionReport,
    MarketSnapshot,
    MomentumPosition,
    OrderIntent,
    Position,
    TokenLabel,
    TradeSignal,
    expiry_from_seconds,
    to_utc_datetime,
    utc_now,
)
from .momentum_controller import MomentumController
from .orderbook import PolymarketOrderBookClient
from .probability_strategy import ProbabilityStrategy
from .risk import RiskManager
from .strategy import ContrarianStrategy


async def run() -> None:
    settings = load_settings()
    logger = configure_logging(settings.logging.log_dir, settings.logging.level)
    journal = TradeJournal(settings.logging.log_dir)

    discovery = GammaMarketDiscovery(settings.api, settings.discovery)
    orderbook = PolymarketOrderBookClient(settings.api)
    market_stream = MarketStreamWatcher(orderbook)
    ops_guard = OperationalGuard(settings.api, settings.guard)
    spot = CoinbaseSpotClient(settings.api)
    risk = RiskManager(settings.risk)
    execution = build_execution_engine(settings.api, settings.execution)

    if settings.execution.is_live and not isinstance(execution, PaperExecutionEngine):
        await _run_live_wallet_preflight(execution=execution, logger=logger)

    # Choose strategy
    if settings.probability_strategy.enabled:
        logger.info("strategy=probability mode=%s live=%s", settings.probability_strategy.mode, settings.execution.is_live)
        await _probability_trading_loop(
            settings=settings,
            logger=logger,
            journal=journal,
            discovery=discovery,
            orderbook=orderbook,
            market_stream=market_stream,
            ops_guard=ops_guard,
            spot=spot,
            risk=risk,
            execution=execution,
        )
        return

    if settings.momentum_strategy.enabled:
        logger.info("strategy=momentum (STRATEGY_ENABLED) live=%s", settings.execution.is_live)
        await _momentum_trading_loop(
            settings=settings,
            logger=logger,
            journal=journal,
            discovery=discovery,
            orderbook=orderbook,
            market_stream=market_stream,
            ops_guard=ops_guard,
            spot=spot,
            risk=risk,
            execution=execution,
        )
        return

    strategy = ContrarianStrategy(settings.strategy)

    market = None
    position: Position | None = None
    last_discovery_monotonic = 0.0
    last_logged_skip_reason: str | None = None
    last_logged_skip_market: str | None = None
    traded_market_ids: set[str] = set()
    last_threshold_log: tuple[str, str, str] | None = None
    last_ack_latency_ms: float | None = None
    last_cancel_latency_ms: float | None = None
    last_heartbeat_monotonic = 0.0
    last_heartbeat_error: str | None = None
    heartbeat_ok = True

    try:
        while True:
            loop = asyncio.get_running_loop()
            loop_time = loop.time()
            if should_refresh_market(
                market,
                loop_time=loop_time,
                last_discovery_monotonic=last_discovery_monotonic,
                market_refresh_seconds=settings.market_refresh_seconds,
                loop_interval_seconds=settings.loop_interval_seconds,
            ):
                market = await discovery.find_active_btc_market()
                try:
                    await orderbook.get_order_book(market.up_token_id)
                    await orderbook.get_order_book(market.down_token_id)
                except ApiError as exc:
                    msg = str(exc)
                    if "No orderbook exists for the requested token id" in msg or ("/book" in msg and "404" in msg):
                        logger.warning(
                            "skipping discovered market without CLOB orderbook slug=%s market_id=%s",
                            getattr(market, "slug", None),
                            getattr(market, "market_id", None),
                        )
                        market = None
                        await asyncio.sleep(settings.loop_interval_seconds)
                        continue
                    raise

                await market_stream.start((market.up_token_id, market.down_token_id))
                last_discovery_monotonic = loop_time
                logger.info("tracking market slug=%s question=%s", market.slug, market.question)

            try:
                snapshot = await orderbook.get_market_snapshot(market)
            except ApiError as exc:
                msg = str(exc)
                if "No orderbook exists for the requested token id" in msg or ("/book" in msg and "404" in msg):
                    logger.warning(
                        "discovered market has no CLOB orderbook; will rediscover slug=%s market_id=%s",
                        getattr(market, "slug", None),
                        getattr(market, "market_id", None),
                    )
                    market = None
                    await market_stream.stop()
                    await asyncio.sleep(settings.loop_interval_seconds)
                    continue
                raise
            spot_snapshot = await spot.get_snapshot()
            spot_samples = spot.recent_samples()

            if loop_time - last_heartbeat_monotonic >= 15.0:
                last_heartbeat_monotonic = loop_time
                try:
                    heartbeat_ok = _heartbeat_is_ok(await execution.heartbeat())
                    last_heartbeat_error = None
                except Exception as exc:
                    heartbeat_ok = False
                    last_heartbeat_error = str(exc)
                    logger.warning("contrarian heartbeat failed error=%s", last_heartbeat_error)

            if position and not position.closed:
                state = snapshot.state_for(position.label)
                best_ask = state.book.best_ask
                best_bid = state.book.best_bid
                if not position.filled and best_ask is not None and best_ask <= position.entry_price:
                    log_key = (market.slug, position.label, "entry_hit")
                    if log_key != last_threshold_log:
                        last_threshold_log = log_key
                        logger.info(
                            "polymarket_entry_hit market=%s buy=%s ask=%.4f entry=%.4f bid=%.4f spot=%.2f",
                            market.slug,
                            position.label,
                            best_ask,
                            position.entry_price,
                            best_bid or 0.0,
                            spot_snapshot.price,
                        )
                elif position.filled and best_bid is not None and best_bid >= position.target_price:
                    log_key = (market.slug, position.label, "target_hit")
                    if log_key != last_threshold_log:
                        last_threshold_log = log_key
                        logger.info(
                            "polymarket_target_hit market=%s sell=%s bid=%.4f target=%.4f bought_at=%.4f spot=%.2f",
                            market.slug,
                            position.label,
                            best_bid,
                            position.target_price,
                            position.avg_entry_price or position.entry_price,
                            spot_snapshot.price,
                        )
                elif position.filled and best_bid is not None and best_bid <= position.stop_price:
                    log_key = (market.slug, position.label, "stop_hit")
                    if log_key != last_threshold_log:
                        last_threshold_log = log_key
                        logger.info(
                            "polymarket_stop_hit market=%s sell=%s bid=%.4f stop=%.4f bought_at=%.4f spot=%.2f",
                            market.slug,
                            position.label,
                            best_bid,
                            position.stop_price,
                            position.avg_entry_price or position.entry_price,
                            spot_snapshot.price,
                        )

            if isinstance(execution, PaperExecutionEngine):
                fills = execution.process_snapshot(snapshot)
                for fill in fills:
                    _apply_fill(fill, position, risk, journal, logger)
                    if position and position.entry_order_id == fill.order_id:
                        position.apply_fill(fill)
                    elif position and position.exit_order_id == fill.order_id:
                        position.apply_fill(fill)
                    if position and position.closed:
                        position.realized_pnl = position.pnl_at(position.avg_exit_price or fill.price)
                        risk.record_closed_trade(position.realized_pnl)
                        journal.log_close(_close_payload(position, fill.order_id))
                        logger.info("position closed pnl=%.4f", position.realized_pnl)
                        position = None
            elif position is not None:
                position, live_fill = await _sync_live_position(execution, position)
                if live_fill is not None:
                    _apply_fill(live_fill, position, risk, journal, logger)
                    position.apply_fill(live_fill)
                    if position.closed:
                        position.realized_pnl = position.pnl_at(position.avg_exit_price or live_fill.price)
                        risk.record_closed_trade(position.realized_pnl)
                        journal.log_close(_close_payload(position, live_fill.order_id))
                        logger.info("position closed pnl=%.4f", position.realized_pnl)
                        position = None

            try:
                open_orders = await execution.get_open_orders(market.market_id)
            except ExecutionError as exc:
                logger.warning(
                    "contrarian open-orders fetch failed market=%s error=%s",
                    market.slug,
                    str(exc),
                )
                open_orders = []
            has_exchange_order = position is not None and any(_matches_position_order(order, position) for order in open_orders)
            infrastructure = await ops_guard.evaluate_infrastructure(
                snapshot,
                market_stream=market_stream,
                ack_latency_ms=last_ack_latency_ms,
                cancel_latency_ms=last_cancel_latency_ms,
                exchange_state_aligned=heartbeat_ok and (
                    position is None
                    or position.closed
                    or has_exchange_order
                    or (position.filled and position.exit_order_id is None)
                ),
            )

            risk_snapshot = risk.snapshot(1 if position and not position.closed else 0)
            if risk_snapshot.blocked:
                logger.warning("risk blocked new trades reason=%s", risk_snapshot.reason)
            elif position is None:
                if market.market_id in traded_market_ids:
                    await asyncio.sleep(settings.loop_interval_seconds)
                    continue

                decision = strategy.analyze(snapshot, spot_samples)
                signal = decision.signal
                if signal is not None:
                    last_logged_skip_reason = None
                    last_logged_skip_market = None
                    size = risk.position_size(signal.entry_price, market.tick_size, market.min_order_size)
                    if size > 0:
                        gate = ops_guard.evaluate_entry(
                            snapshot,
                            signal,
                            size=size,
                            min_signal_confidence=settings.strategy.min_signal_confidence,
                            infrastructure=infrastructure,
                            has_open_order=bool(open_orders),
                        )
                        risk_gate = risk.assess_entry(
                            market_id=market.market_id,
                            side=signal.buy_label,
                            size=size,
                            entry_price=signal.entry_price,
                            open_position=position,
                            infrastructure=infrastructure,
                        )
                        if gate.allowed and not risk_gate.blocked:
                            journal.log_signal(signal)
                            journal.log_snapshot(_snapshot_payload(snapshot, spot_snapshot.price, infrastructure, position))
                            intent = OrderIntent(
                                token_id=signal.token_id,
                                side="BUY",
                                price=signal.entry_price,
                                size=size,
                                post_only=signal.post_only,
                                reason=signal.thesis,
                                order_type=settings.execution.passive_order_type,
                                expires_at=_passive_expiry(snapshot, signal.expires_at, settings),
                                client_order_id=_client_order_id("entry"),
                            )
                            # POST ORDER ENTRY (contrarian live/paper)
                            try:
                                report = await execution.place_limit_order(intent)
                            except ExecutionError as exc:
                                logger.warning(
                                    "contrarian ENTRY POST FAILED side=%s token=%s price=%.4f size=%.2f error=%s",
                                    signal.buy_label,
                                    signal.token_id,
                                    signal.entry_price,
                                    size,
                                    str(exc),
                                )
                            else:
                                last_ack_latency_ms = _latency_from_report(report)
                                journal.log_order(report)
                                logger.info(
                                    "contrarian ENTRY POSTED order_id=%s token=%s price=%.4f size=%.2f order_type=%s status=%s",
                                    report.order_id,
                                    report.token_id,
                                    report.price,
                                    report.size,
                                    report.order_type,
                                    report.status,
                                )
                                position = Position.from_signal(market.market_id, signal, size, report.order_id)
                                position.last_update_at = report.acknowledged_at or report.created_at
                                traded_market_ids.add(market.market_id)
                                if report.filled_size > 0:
                                    position.apply_fill(report)
                        else:
                            reason = gate.reason or risk_gate.reason or "entry_gate_failed"
                            logger.info("skip trade reason=%s market=%s", reason, market.slug)
                            journal.log_skip(
                                {
                                    "market_id": market.market_id,
                                    "slug": market.slug,
                                    "question": market.question,
                                    "skip_reason": reason,
                                    "spot_price": spot_snapshot.price,
                                    "diagnostics": {**decision.diagnostics, **gate.details},
                                }
                            )
                elif decision.skip_reason in {"dangerous_up_continuation", "dangerous_down_continuation"}:
                    if decision.skip_reason != last_logged_skip_reason or market.market_id != last_logged_skip_market:
                        journal.log_skip(
                            {
                                "market_id": market.market_id,
                                "slug": market.slug,
                                "question": market.question,
                                "skip_reason": decision.skip_reason,
                                "spot_price": spot_snapshot.price,
                                "diagnostics": decision.diagnostics,
                            }
                        )
                        logger.info("skip trade reason=%s market=%s", decision.skip_reason, market.slug)
                        last_logged_skip_reason = decision.skip_reason
                        last_logged_skip_market = market.market_id
            elif not position.filled:
                position, cancelled, last_cancel_latency_ms = await _manage_working_entry(
                    execution=execution,
                    snapshot=snapshot,
                    settings=settings,
                    position=position,
                    infrastructure=infrastructure,
                    logger=logger,
                    journal=journal,
                )
                if cancelled:
                    traded_market_ids.discard(market.market_id)
            elif not position.closed and position.exit_order_id is None:
                exit_decision = strategy.exit_decision(position, snapshot, spot_samples)
                if exit_decision is not None:
                    journal.log_snapshot(_snapshot_payload(snapshot, spot_snapshot.price, infrastructure, position))
                    intent = OrderIntent(
                        token_id=position.token_id,
                        side=exit_decision.side,
                        price=exit_decision.price,
                        size=max(position.filled_size - position.closed_size, 0.0),
                        post_only=exit_decision.post_only,
                        reason=exit_decision.reason,
                        order_type=settings.execution.aggressive_order_type,
                        expires_at=_passive_expiry(snapshot, snapshot.captured_at + timedelta(seconds=30), settings),
                        client_order_id=_client_order_id("exit"),
                    )
                    # POST ORDER EXIT (contrarian live/paper)
                    try:
                        report = await execution.place_limit_order(intent)
                    except ExecutionError as exc:
                        logger.warning(
                            "contrarian EXIT POST FAILED order_id=%s reason=%s price=%.4f size=%.2f error=%s",
                            position.exit_order_id,
                            exit_decision.reason,
                            exit_decision.price,
                            max(position.filled_size - position.closed_size, 0.0),
                            str(exc),
                        )
                    else:
                        last_ack_latency_ms = _latency_from_report(report)
                        position.exit_order_id = report.order_id
                        position.last_update_at = report.acknowledged_at or report.created_at
                        journal.log_order(report)
                        logger.info(
                            "contrarian EXIT POSTED order_id=%s reason=%s price=%.4f order_type=%s status=%s",
                            report.order_id,
                            exit_decision.reason,
                            report.price,
                            report.order_type,
                            report.status,
                        )
                        if report.filled_size > 0:
                            position.apply_fill(report)
                            if position.closed:
                                position.realized_pnl = position.pnl_at(position.avg_exit_price or report.price)
                                risk.record_closed_trade(position.realized_pnl)
                                journal.log_close(_close_payload(position, report.order_id, exit_decision.reason))
                                logger.info("position closed pnl=%.4f", position.realized_pnl)
                                position = None

            await asyncio.sleep(settings.loop_interval_seconds)
    finally:
        try:
            await market_stream.stop()
        except Exception:
            pass
        try:
            await ops_guard.close()
        except Exception:
            pass
        if settings.execution.is_live:
            try:
                await execution.cancel_all()
            except Exception:
                pass
        await discovery.close()
        await orderbook.close()
        await spot.close()
        await execution.close()


async def _manage_working_entry(
    *,
    execution,
    snapshot: MarketSnapshot,
    settings: BotSettings,
    position: Position,
    infrastructure,
    logger,
    journal: TradeJournal,
) -> tuple[Position | None, bool, float | None]:
    state = snapshot.state_for(position.label)
    order_age_seconds = (snapshot.captured_at - (position.last_update_at or position.entered_at)).total_seconds()
    desired_price = _passive_buy_price(state.book.best_bid, state.book.best_ask, snapshot.market.tick_size)
    should_replace = (
        desired_price is not None
        and desired_price > position.entry_price
        and order_age_seconds >= settings.execution.cancel_replace_cooldown_seconds
        and not infrastructure.degraded
    )
    should_cancel = order_age_seconds >= settings.execution.stale_order_seconds or infrastructure.degraded
    if not (should_replace or should_cancel):
        return position, False, None

    cancel_started = time.perf_counter()
    cancel_result = await execution.cancel_order(position.entry_order_id)
    cancel_latency_ms = (time.perf_counter() - cancel_started) * 1000.0
    journal.log_order({
        "event": "cancel",
        "order_id": position.entry_order_id,
        "cancel_result": cancel_result,
        "cancel_latency_ms": cancel_latency_ms,
    })
    logger.info("cancelled stale entry order_id=%s latency_ms=%.2f", position.entry_order_id, cancel_latency_ms)

    if not should_replace:
        return None, True, cancel_latency_ms

    replacement_intent = OrderIntent(
        token_id=position.token_id,
        side="BUY",
        price=desired_price,
        size=max(position.size - position.filled_size, 0.0),
        post_only=position.maker_intended,
        reason=position.thesis,
        order_type=settings.execution.passive_order_type,
        expires_at=_passive_expiry(snapshot, position.expires_at, settings),
        client_order_id=_client_order_id("replace"),
    )
    report = await execution.place_limit_order(replacement_intent)
    journal.log_order(report)
    old_price = position.entry_price
    position.entry_order_id = report.order_id
    position.entry_price = desired_price
    position.last_update_at = report.acknowledged_at or report.created_at
    logger.info("replaced entry order old_price=%.4f new_price=%.4f", old_price, desired_price)
    if report.filled_size > 0:
        position.apply_fill(report)
    return position, False, cancel_latency_ms


async def _sync_live_position(execution, position: Position) -> tuple[Position, ExecutionReport | None]:
    if not position.filled:
        order_id = position.entry_order_id
        side = "BUY"
        already_applied = position.filled_size
    elif position.exit_order_id and not position.closed:
        order_id = position.exit_order_id
        side = "SELL"
        already_applied = position.closed_size
    else:
        return position, None

    payload = await execution.get_order(order_id)
    status = str(payload.get("status") or payload.get("state") or "").lower()
    if status not in {"filled", "matched", "partially_filled", "partial"}:
        return position, None

    cumulative_filled_size = float(
        payload.get("filled_size")
        or payload.get("matchedSize")
        or payload.get("size_matched")
        or payload.get("filled")
        or position.size
    )
    fill_delta = max(cumulative_filled_size - already_applied, 0.0)
    if fill_delta <= 0:
        return position, None

    report = ExecutionReport(
        order_id=order_id,
        status=status,
        token_id=position.token_id,
        side=side,
        price=float(payload.get("price") or position.entry_price),
        size=float(payload.get("original_size") or payload.get("size") or position.size),
        post_only=position.maker_intended,
        created_at=position.last_update_at or position.entered_at,
        order_type="GTD" if position.maker_intended else "FAK",
        filled_size=fill_delta,
        remaining_size=float(payload.get("remaining_size") or 0.0),
        liquidity_role="maker" if position.maker_intended else "taker",
        acknowledged_at=position.last_update_at or position.entered_at,
        raw=payload,
    )
    return position, report


def _apply_fill(fill: ExecutionReport, position: Position | None, risk: RiskManager, journal: TradeJournal, logger) -> None:
    journal.log_fill(fill)
    logger.info(
        "fill order_id=%s status=%s filled_size=%.2f remaining_size=%s",
        fill.order_id,
        fill.status,
        fill.filled_size,
        fill.remaining_size,
    )
    if position is None:
        return
    if position.exit_order_id == fill.order_id and fill.filled_size > 0 and position.closed:
        position.realized_pnl = position.pnl_at(position.avg_exit_price or fill.price)
        risk.record_closed_trade(position.realized_pnl)


def _close_payload(position: Position, order_id: str, reason: str | None = None) -> dict[str, object]:
    return {
        "order_id": order_id,
        "market_id": position.market_id,
        "label": position.label,
        "pnl": position.realized_pnl,
        "reason": reason,
        "maker_fills": position.maker_fills,
        "taker_fills": position.taker_fills,
        "fees_paid": position.fees_paid,
        "rebates_earned": position.rebates_earned,
    }


def _snapshot_payload(snapshot: MarketSnapshot, spot_price: float, infrastructure, position: Position | None) -> dict[str, object]:
    return {
        "market_id": snapshot.market.market_id,
        "slug": snapshot.market.slug,
        "spot_price": spot_price,
        "captured_at": snapshot.captured_at.isoformat(),
        "seconds_to_expiry": snapshot.market.seconds_to_expiry,
        "up": {
            "best_bid": snapshot.up.book.best_bid,
            "best_ask": snapshot.up.book.best_ask,
            "spread": snapshot.up.book.spread,
            "midpoint": snapshot.up.book.midpoint,
            "top_depth": snapshot.up.book.top_book_depth,
            "imbalance": snapshot.up.book.top_book_imbalance,
        },
        "down": {
            "best_bid": snapshot.down.book.best_bid,
            "best_ask": snapshot.down.book.best_ask,
            "spread": snapshot.down.book.spread,
            "midpoint": snapshot.down.book.midpoint,
            "top_depth": snapshot.down.book.top_book_depth,
            "imbalance": snapshot.down.book.top_book_imbalance,
        },
        "infrastructure": {
            "geoblock_ok": infrastructure.geoblock_ok,
            "market_ws_healthy": infrastructure.market_ws_healthy,
            "clock_skew_seconds": infrastructure.clock_skew_seconds,
            "book_staleness_seconds": infrastructure.book_staleness_seconds,
            "reasons": list(infrastructure.reasons),
        },
        "position": None if position is None else {
            "label": position.label,
            "size": position.size,
            "filled_size": position.filled_size,
            "avg_entry_price": position.avg_entry_price,
            "fees_paid": position.fees_paid,
            "rebates_earned": position.rebates_earned,
        },
    }


def _passive_expiry(snapshot: MarketSnapshot, desired_expiry, settings: BotSettings):
    max_expiry = snapshot.captured_at + timedelta(seconds=settings.execution.passive_order_ttl_seconds)
    if snapshot.market.end_time is not None:
        max_expiry = min(max_expiry, snapshot.market.end_time - timedelta(seconds=60))
    return min(desired_expiry, max_expiry)


def _latency_from_report(report: ExecutionReport) -> float | None:
    raw_latency = report.raw.get("ack_latency_ms")
    if raw_latency is None:
        return None
    return float(raw_latency)


def _matches_position_order(order: dict[str, object], position: Position) -> bool:
    order_id = str(order.get("id") or order.get("orderID") or "")
    return order_id in {position.entry_order_id, position.exit_order_id}


def _client_order_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:12]}"


def _normalize_usdc_amount(raw: object) -> float:
    value = float(raw or 0.0)
    # py-clob-client commonly returns USDC balance/allowance in 6-decimal base units.
    return value / 1_000_000 if abs(value) > 1_000 else value


def _extract_allowance_usdc(balance_data: dict[str, object]) -> float:
    direct = balance_data.get("allowance")
    if direct is not None:
        return _normalize_usdc_amount(direct)

    allowances = balance_data.get("allowances")
    if isinstance(allowances, dict):
        normalized = [_normalize_usdc_amount(value) for value in allowances.values()]
        return max(normalized, default=0.0)
    return 0.0


def _normalize_share_amount(raw: object) -> float:
    value = float(raw or 0.0)
    # Conditional token balances/allowances are commonly 6-decimal base units.
    return value / 1_000_000 if abs(value) > 1_000 else value


def _clob_round_down_order_size(size: float, *, decimals: int = 2) -> float:
    """Match py_clob_client OrderBuilder round_down(..., round_config.size) (size=2 for standard markets)."""
    if size <= 0:
        return 0.0
    scale = 10**decimals
    return math.floor(size * scale + 1e-10) / scale


def _extract_available_shares(balance_data: dict[str, object]) -> float:
    balance = _normalize_share_amount(balance_data.get("balance"))
    allowance_raw = balance_data.get("allowance")
    if allowance_raw is not None:
        allowance = _normalize_share_amount(allowance_raw)
        capped = max(0.0, min(balance, allowance))
    else:
        allowances = balance_data.get("allowances")
        if isinstance(allowances, dict):
            normalized = [_normalize_share_amount(value) for value in allowances.values()]
            allowance = max(normalized, default=balance)
            capped = max(0.0, min(balance, allowance))
        else:
            capped = max(0.0, balance)

    # CLOB can report min(balance, allowance) slightly below wallet balance right after a fill.
    # That produced partial SELLs (e.g. 6.9 vs 7.0). Prefer balance when the gap is dust-sized.
    gap = balance - capped
    dust = max(1e-9, min(0.25, balance * 0.03))
    if gap > 0 and gap <= dust:
        return max(0.0, balance)
    return capped


def _momentum_entered_markets_path(settings: BotSettings) -> Path:
    return Path(settings.logging.log_dir) / "momentum_entered_markets.txt"


def _load_entered_markets(path: Path) -> set[str]:
    try:
        if not path.exists():
            return set()
        raw = path.read_text(encoding="utf-8")
    except Exception:
        return set()
    markets = {line.strip() for line in raw.splitlines() if line.strip()}
    return markets


def _persist_entered_market(path: Path, market_id: str) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(f"{market_id}\n")
    except Exception:
        # Best-effort persistence; trading loop still runs.
        return


def _open_orders_have_momentum_entry(open_orders: list[dict[str, object]]) -> bool:
    for order in open_orders:
        for key in ("client_order_id", "clientOrderId", "clientOrderID", "client_id"):
            value = order.get(key)
            if value and "mom-entry" in str(value):
                return True
    return False


def _momentum_market_allows_single_trade(
    *,
    market_id: str,
    traded_market_ids: set[str],
    open_orders: list[dict[str, object]],
    entered_markets_file: Path,
) -> tuple[bool, str | None]:
    """
    Enforce "one entry/exit cycle per market".

    - If we already traded this market_id (memory or persisted), block new entries.
    - If there is already a live mom-entry open order on the exchange, treat the market as traded.
    """
    if market_id in traded_market_ids:
        return False, "already_traded_market"
    if open_orders and _open_orders_have_momentum_entry(open_orders):
        return False, "existing_mom_entry_open_order"
    return True, None


async def _run_live_wallet_preflight(*, execution, logger) -> None:
    auth = await execution.get_auth_diagnostics()
    logger.info(
        "live auth signer=%s funder=%s signature_type=%s api_creds=%s source=%s api_key=%s",
        auth.get("signer_address") or "unknown",
        auth.get("funder_address") or "unknown",
        auth.get("signature_type"),
        auth.get("has_api_creds"),
        auth.get("api_creds_source") or "unknown",
        auth.get("api_key_prefix") or "none",
    )
    try:
        balance_data = await execution.get_balance_allowance()
    except ExecutionError as exc:
        raise ExecutionError(f"Live wallet preflight failed: {exc}") from exc

    balance = _normalize_usdc_amount(balance_data.get("balance"))
    allowance = _extract_allowance_usdc(balance_data)
    logger.info(
        "live wallet preflight balance_usdc=%.2f allowance_usdc=%.2f",
        balance,
        allowance,
    )

    if balance <= 0:
        raise ExecutionError("Live wallet preflight failed: trading balance is $0.00")
    if allowance <= 0:
        raise ExecutionError("Live wallet preflight failed: allowance is $0.00")


def _heartbeat_is_ok(payload: object) -> bool:
    if isinstance(payload, dict):
        return bool(payload.get("ok", True))
    if isinstance(payload, str):
        normalized = payload.strip().lower()
        if normalized in {"", "ok", "true", "healthy", "success"}:
            return True
        if normalized in {"false", "error", "failed"}:
            return False
        return True
    if isinstance(payload, bool):
        return payload
    return bool(payload) if payload is not None else True


def _momentum_side_to_label(side: str) -> TokenLabel:
    return "UP" if side == "YES" else "DOWN"


def _momentum_round_tick(price: float, tick_size: float) -> float:
    if tick_size <= 0:
        return round(price, 6)
    steps = round(price / tick_size)
    return round(max(steps * tick_size, tick_size), 6)


def _momentum_entry_size(settings: BotSettings, risk: RiskManager, market, entry_price: float) -> float:
    base = risk.position_size(entry_price, market.tick_size, market.min_order_size)
    if base <= 0:
        return 0.0
    cap_shares = settings.momentum_strategy.max_position_usd / max(entry_price, 0.01)
    capped = min(base, cap_shares)
    if capped < market.min_order_size:
        return 0.0
    # Production guardrail: never enter a position that cannot be exited due to min order size.
    # Some fills end up with slightly fewer *sellable* shares (fees/rounding/allowance).
    #
    # Tune via env:
    # - MOMENTUM_MIN_EXIT_BUFFER_SHARES=1 (default)
    # - Set to 0 to allow min-size entries (risk: stop-loss may be un-exitable).
    try:
        min_exit_buffer_shares = float(os.getenv("MOMENTUM_MIN_EXIT_BUFFER_SHARES", "1.0"))
    except Exception:
        min_exit_buffer_shares = 1.0
    min_enter_shares = market.min_order_size + min_exit_buffer_shares
    if cap_shares < min_enter_shares:
        return 0.0

    max_affordable = float(int(min(capped, cap_shares)))
    if max_affordable < min_enter_shares:
        return 0.0
    return max_affordable


def _momentum_synthetic_signal(
    settings: BotSettings,
    snapshot: MarketSnapshot,
    side: str,
    entry_price: float,
    size: float,
) -> TradeSignal:
    label = _momentum_side_to_label(side)
    token_id = snapshot.market.up_token_id if label == "UP" else snapshot.market.down_token_id
    ms = settings.momentum_strategy
    return TradeSignal(
        buy_label=label,
        token_id=token_id,
        setup="momentum_continuation",
        entry_price=entry_price,
        target_price=ms.target_exit_range_min,
        stop_price=ms.stop_loss_range_max,
        expected_edge=max(ms.target_exit_range_min - entry_price, 0.001),
        estimated_cost=entry_price * size,
        confidence=1.0,
        thesis="momentum_executable_entry",
        invalidate_on_spot_breakout=False,
        post_only=False,
        expires_at=expiry_from_seconds(
            max(15, min(int(snapshot.market.seconds_to_expiry or 300), 3600))
        ),
        diagnostics={"strategy": "momentum"},
    )


def _open_orders_match_momentum(open_orders: list[dict[str, object]], mom_pos: MomentumPosition) -> bool:
    ids = {oid for oid in (mom_pos.entry_order_id, mom_pos.exit_order_id) if oid}
    if not ids:
        return False
    for order in open_orders:
        oid = str(order.get("id") or order.get("orderID") or "")
        if oid in ids:
            return True
    return False


async def _momentum_sync_entry_fill(execution, pos: MomentumPosition) -> None:
    if pos.filled or not pos.entry_order_id:
        return
    payload = await execution.get_order(pos.entry_order_id)
    status = str(payload.get("status") or payload.get("state") or "").lower()
    if status not in {"filled", "matched", "partially_filled", "partial"}:
        return
    cum = float(
        payload.get("filled_size")
        or payload.get("matchedSize")
        or payload.get("size_matched")
        or payload.get("filled")
        or 0.0
    )
    if cum <= 0:
        return
    pos.filled_size = min(cum, pos.size)
    pos.avg_fill_price = float(payload.get("price") or pos.entry_executable_price)
    if pos.filled_size >= pos.size * 0.999 or status in {"filled", "matched"}:
        pos.filled = True


def _filled_price_from_order_payload(payload: dict[str, object], fallback_price: float) -> float | None:
    status = str(payload.get("status") or payload.get("state") or "").lower()
    if status not in {"filled", "matched"}:
        return None
    raw_price = payload.get("price")
    if isinstance(raw_price, (int, float, str)):
        try:
            return float(raw_price)
        except (TypeError, ValueError):
            return fallback_price
    return fallback_price


def _momentum_fill_in_expected_band(
    settings: BotSettings,
    *,
    phase: str,
    fill_price: float,
    exit_reason: str | None = None,
) -> tuple[bool, str]:
    ms = settings.momentum_strategy
    if phase == "entry":
        lo = float(ms.entry_range_min)
        hi = float(ms.entry_range_max)
        return (lo <= fill_price <= hi), f"[{lo:.2f},{hi:.2f}]"

    if phase == "exit" and exit_reason == "target_hit":
        lo = float(ms.target_exit_range_min)
        hi = float(ms.target_exit_range_max)
        return (lo <= fill_price <= hi), f"[{lo:.2f},{hi:.2f}]"

    if phase == "exit" and exit_reason == "stop_loss":
        lo = float(ms.stop_loss_range_min)
        hi = float(ms.stop_loss_range_max)
        return (lo <= fill_price <= hi), f"[{lo:.2f},{hi:.2f}]"

    return True, "n/a"


def _is_fak_no_match_error(message: str) -> bool:
    text = (message or "").lower()
    return "no orders found to match" in text


async def _probability_trading_loop(
    *,
    settings: BotSettings,
    logger,
    journal: TradeJournal,
    discovery: GammaMarketDiscovery,
    orderbook: PolymarketOrderBookClient,
    market_stream: MarketStreamWatcher,
    ops_guard: OperationalGuard,
    spot: CoinbaseSpotClient,
    risk: RiskManager,
    execution,
) -> None:
    """
    Main event loop for probability-based strategy.
    
    TODO: Full implementation - this is a placeholder.
    For now, just log that we're running probability strategy.
    """
    strategy = ProbabilityStrategy(settings.probability_strategy)
    logger.info("probability_strategy initialized mode=%s", settings.probability_strategy.mode)
    
    market = None
    position: Position | None = None
    last_discovery_monotonic = 0.0
    
    try:
        while True:
            loop = asyncio.get_running_loop()
            loop_time = loop.time()
            
            # Discover market periodically
            if should_refresh_market(
                market,
                loop_time=loop_time,
                last_discovery_monotonic=last_discovery_monotonic,
                market_refresh_seconds=settings.market_refresh_seconds,
                loop_interval_seconds=settings.loop_interval_seconds,
            ):
                try:
                    market = await discovery.find_active_btc_market()
                    logger.info("discovered market slug=%s", market.slug)
                    last_discovery_monotonic = loop_time
                except Exception as exc:
                    logger.error("market discovery failed error=%s", str(exc)[:100])
                    await asyncio.sleep(settings.loop_interval_seconds)
                    continue
            
            if market is None:
                await asyncio.sleep(settings.loop_interval_seconds)
                continue
            
            # Get market snapshot
            try:
                snapshot = await orderbook.get_market_snapshot(market)
            except Exception as exc:
                logger.error("snapshot fetch failed error=%s", str(exc)[:100])
                await asyncio.sleep(settings.loop_interval_seconds)
                continue
            
            # Get spot and price feeds (TODO: real implementation)
            try:
                spot_snapshot = await spot.get_snapshot()
                spot_samples = spot.recent_samples()
                chainlink_price = spot_snapshot.price  # TODO: real Chainlink oracle
                binance_price = spot_snapshot.price  # TODO: real Binance API
            except Exception as exc:
                logger.warning("price feed fetch failed error=%s", str(exc)[:50])
                await asyncio.sleep(settings.loop_interval_seconds)
                continue
            
            # Analyze with strategy
            try:
                decision = strategy.analyze(
                    snapshot=snapshot,
                    spot_samples=spot_samples,
                    chainlink_price=chainlink_price,
                    binance_price=binance_price,
                )
            except Exception as exc:
                logger.error("strategy analyze failed error=%s", str(exc)[:100])
                await asyncio.sleep(settings.loop_interval_seconds)
                continue
            
            # Log decision
            if decision.signal:
                logger.info(
                    "trade_signal market=%s side=%s price=%.4f edge=%.1fbps",
                    market.slug,
                    decision.signal.buy_label,
                    decision.signal.entry_price,
                    decision.signal.edge_bps or 0.0,
                )
                # TODO: Execute position
            elif decision.skip_reason:
                logger.debug("skip_trade market=%s reason=%s", market.slug, decision.skip_reason)
            
            await asyncio.sleep(settings.loop_interval_seconds)
    
    except Exception as exc:
        logger.error("probability_loop unexpected error error=%s", str(exc)[:200])
        raise


async def _momentum_trading_loop(
    *,
    settings: BotSettings,
    logger,
    journal: TradeJournal,
    discovery: GammaMarketDiscovery,
    orderbook: PolymarketOrderBookClient,
    market_stream: MarketStreamWatcher,
    ops_guard: OperationalGuard,
    spot: CoinbaseSpotClient,
    risk: RiskManager,
    execution,
) -> None:
    momentum = MomentumController(
        settings.momentum_strategy,
        db_path=f"{settings.logging.log_dir}/momentum_trades.db",
        is_live=settings.execution.is_live,
    )
    # Persist "one entry per market" across restarts.
    entered_markets_file = _momentum_entered_markets_path(settings)
    traded_market_ids: set[str] = set(_load_entered_markets(entered_markets_file))
    try:
        recent = momentum.repository.get_recent_trades(limit=2000)
        traded_market_ids = {t.market_id for t in recent if getattr(t, "market_id", None)}
    except Exception:
        pass
    market = None
    last_discovery_monotonic = 0.0
    last_discovery_attempt_monotonic = 0.0
    last_ack_latency_ms: float | None = None
    last_heartbeat_monotonic = 0.0
    last_status_heartbeat_monotonic = 0.0
    last_open_orders_poll_monotonic = 0.0
    last_open_orders_error_log_monotonic = 0.0
    cached_open_orders: list[dict[str, object]] = []
    last_entry_fill_poll_monotonic = 0.0
    last_exit_fill_poll_monotonic = 0.0
    last_entry_check_monotonic = 0.0
    last_entry_attempt_monotonic = 0.0
    last_exit_attempt_monotonic = 0.0
    last_exit_deferred_log_monotonic = 0.0
    last_discovery_error_log_monotonic = 0.0
    last_snapshot_error_log_monotonic = 0.0
    last_order_sync_error_monotonic = 0.0
    last_heartbeat_error: str | None = None
    heartbeat_ok = True
    last_skip_log: tuple[str, str] | None = None
    restrictions_bypassed = settings.momentum_strategy.bypass_entry_restrictions

    try:
        while True:
            loop = asyncio.get_running_loop()
            loop_time = loop.time()
            active_on_tracked_market = (
                market is not None and momentum.get_active_position(market.market_id) is not None
            )
            if (
                should_refresh_market(
                    market,
                    loop_time=loop_time,
                    last_discovery_monotonic=last_discovery_monotonic,
                    market_refresh_seconds=settings.market_refresh_seconds,
                    loop_interval_seconds=settings.loop_interval_seconds,
                )
                and not active_on_tracked_market
            ):
                discovery_cooldown = float(settings.market_refresh_seconds)
                if market is not None:
                    seconds_to_expiry = market.seconds_to_expiry
                    if seconds_to_expiry is None:
                        discovery_cooldown = max(discovery_cooldown, 10.0)
                    elif seconds_to_expiry > 120:
                        discovery_cooldown = max(discovery_cooldown, 15.0)
                    elif seconds_to_expiry > 45:
                        discovery_cooldown = max(discovery_cooldown, 5.0)

                if (
                    market is not None
                    and last_discovery_attempt_monotonic
                    and loop_time - last_discovery_attempt_monotonic < discovery_cooldown
                ):
                    pass
                else:
                    last_discovery_attempt_monotonic = loop_time
                    try:
                        discovered = await discovery.find_active_btc_market()
                    except ApiError as exc:
                        if (
                            not last_discovery_error_log_monotonic
                            or loop_time - last_discovery_error_log_monotonic >= 10.0
                        ):
                            last_discovery_error_log_monotonic = loop_time
                            logger.warning("momentum: market discovery failed error=%s", str(exc))
                        if market is None:
                            await asyncio.sleep(settings.loop_interval_seconds)
                            continue
                        # Keep trading on the currently tracked market and retry discovery later.
                        last_discovery_monotonic = loop_time
                        discovered = market

                    same_market = (
                        market is not None
                        and discovered.market_id == market.market_id
                        and discovered.up_token_id == market.up_token_id
                        and discovered.down_token_id == market.down_token_id
                    )

                    if same_market:
                        market = discovered
                        last_discovery_monotonic = loop_time
                    else:
                        market = discovered
                        try:
                            await orderbook.get_order_book(market.up_token_id)
                            await orderbook.get_order_book(market.down_token_id)
                        except ApiError as exc:
                            msg = str(exc)
                            if "No orderbook exists for the requested token id" in msg or ("/book" in msg and "404" in msg):
                                logger.warning(
                                    "momentum: skipping market without CLOB orderbook slug=%s",
                                    getattr(market, "slug", None),
                                )
                                market = None
                                await asyncio.sleep(settings.loop_interval_seconds)
                                continue
                            raise

                        await market_stream.start((market.up_token_id, market.down_token_id))
                        last_discovery_monotonic = loop_time
                        logger.info("momentum: tracking market slug=%s question=%s", market.slug, market.question)

            try:
                snapshot = await orderbook.get_market_snapshot(market)
            except ApiError as exc:
                msg = str(exc)
                if "No orderbook exists for the requested token id" in msg or ("/book" in msg and "404" in msg):
                    logger.warning("momentum: lost orderbook; rediscovering slug=%s", getattr(market, "slug", None))
                    market = None
                    await market_stream.stop()
                    await asyncio.sleep(settings.loop_interval_seconds)
                    continue
                if (
                    not last_snapshot_error_log_monotonic
                    or loop_time - last_snapshot_error_log_monotonic >= 10.0
                ):
                    last_snapshot_error_log_monotonic = loop_time
                    logger.warning(
                        "momentum: market snapshot failed slug=%s error=%s",
                        getattr(market, "slug", None),
                        msg or repr(exc),
                    )
                await asyncio.sleep(settings.loop_interval_seconds)
                continue

            spot_snapshot = await spot.get_snapshot()

            if loop_time - last_heartbeat_monotonic >= 15.0:
                last_heartbeat_monotonic = loop_time
                try:
                    heartbeat_ok = _heartbeat_is_ok(await execution.heartbeat())
                    last_heartbeat_error = None
                except Exception as exc:
                    heartbeat_ok = False
                    last_heartbeat_error = str(exc)
                    logger.warning("momentum heartbeat failed error=%s", last_heartbeat_error)

            mom_pos = momentum.get_active_position(market.market_id)
            should_poll_open_orders = (
                mom_pos is not None
                or not cached_open_orders
                or (loop_time - last_open_orders_poll_monotonic >= 5.0)
            )
            if should_poll_open_orders:
                try:
                    open_orders = await execution.get_open_orders(market.market_id)
                except ExecutionError as exc:
                    if (
                        not last_open_orders_error_log_monotonic
                        or loop_time - last_open_orders_error_log_monotonic >= 15.0
                    ):
                        last_open_orders_error_log_monotonic = loop_time
                        logger.warning(
                            "momentum open-orders fetch failed market=%s error=%s; using cached_open_orders=%d",
                            market.slug,
                            str(exc),
                            len(cached_open_orders),
                        )
                    open_orders = cached_open_orders
                else:
                    cached_open_orders = open_orders
                    last_open_orders_poll_monotonic = loop_time
            else:
                open_orders = cached_open_orders

            if settings.execution.is_live and not isinstance(execution, PaperExecutionEngine):
                if mom_pos:
                    was_filled = bool(mom_pos.filled)
                    should_poll_entry_fill = (
                        bool(mom_pos.entry_order_id)
                        and not mom_pos.filled
                        and (
                            not last_entry_fill_poll_monotonic
                            or loop_time - last_entry_fill_poll_monotonic >= 2.0
                        )
                    )
                    if should_poll_entry_fill:
                        last_entry_fill_poll_monotonic = loop_time
                        try:
                            await _momentum_sync_entry_fill(execution, mom_pos)
                        except ExecutionError as exc:
                            if (
                                not last_order_sync_error_monotonic
                                or loop_time - last_order_sync_error_monotonic >= 10.0
                            ):
                                last_order_sync_error_monotonic = loop_time
                                logger.warning(
                                    "momentum entry fill sync failed order_id=%s error=%s",
                                    mom_pos.entry_order_id,
                                    str(exc),
                                )
                    if (not was_filled) and mom_pos.filled:
                        if mom_pos.avg_fill_price is not None:
                            in_band, expected = _momentum_fill_in_expected_band(
                                settings,
                                phase="entry",
                                fill_price=float(mom_pos.avg_fill_price),
                            )
                            if not in_band:
                                logger.error(
                                    "momentum ENTRY FILL RANGE VIOLATION side=%s fill_price=%.4f expected=%s",
                                    mom_pos.side,
                                    float(mom_pos.avg_fill_price),
                                    expected,
                                )
                        traded_market_ids.add(market.market_id)
                        _persist_entered_market(entered_markets_file, market.market_id)
                    if mom_pos.entry_order_id and not mom_pos.filled:
                        logger.debug(
                            "momentum order status=entry_pending order_id=%s side=%s filled_size=%.4f/%.4f",
                            mom_pos.entry_order_id,
                            mom_pos.side,
                            mom_pos.filled_size,
                            mom_pos.size,
                        )
            elif mom_pos:
                momentum.update_position(snapshot)

            signal = momentum.evaluate_market(snapshot, spot_snapshot, None, None, 0.0)

            # Diagnostic: keep noisy "why not eligible" at DEBUG.
            if not signal.recommended_side:
                logger.debug(
                    "momentum entry not eligible: yes=%s (blocks: %s) | no=%s (blocks: %s)",
                    signal.yes_eligible,
                    "; ".join(signal.reasons_yes_blocked) if signal.reasons_yes_blocked else "none",
                    signal.no_eligible,
                    "; ".join(signal.reasons_no_blocked) if signal.reasons_no_blocked else "none",
                )

            # Terminal heartbeat for quick live monitoring.
            if loop_time - last_status_heartbeat_monotonic >= 3.0:
                last_status_heartbeat_monotonic = loop_time
                logger.debug(
                    "momentum heartbeat slug=%s up_token=%s down_token=%s up_bid=%.6f up_ask=%.6f down_bid=%.6f down_ask=%.6f up_spread=%.6f down_spread=%.6f up_last=%.6f down_last=%.6f up_age_ms=%.0f down_age_ms=%.0f ws_last=%s rec_side=%s yes=%s no=%s pos=%s entry_order=%s exit_order=%s",
                    market.slug,
                    market.up_token_id,
                    market.down_token_id,
                    snapshot.up.book.best_bid or 0.0,
                    snapshot.up.book.best_ask or 0.0,
                    snapshot.down.book.best_bid or 0.0,
                    snapshot.down.book.best_ask or 0.0,
                    snapshot.up.book.spread or 0.0,
                    snapshot.down.book.spread or 0.0,
                    snapshot.up.recent_price or 0.0,
                    snapshot.down.recent_price or 0.0,
                    max(0.0, (snapshot.captured_at - snapshot.up.book.timestamp).total_seconds() * 1000.0),
                    max(0.0, (snapshot.captured_at - snapshot.down.book.timestamp).total_seconds() * 1000.0),
                    market_stream.status().get("last_message_at"),
                    signal.recommended_side,
                    signal.yes_eligible,
                    signal.no_eligible,
                    "active" if mom_pos else "none",
                    None if mom_pos is None else mom_pos.entry_order_id,
                    None if mom_pos is None else mom_pos.exit_order_id,
                )

            has_momentum_order = bool(mom_pos and _open_orders_match_momentum(open_orders, mom_pos))
            exchange_state_aligned = heartbeat_ok and (
                mom_pos is None
                or has_momentum_order
                or (mom_pos.entry_order_id and not mom_pos.filled)
                or (mom_pos.exit_order_id is not None)
                or (not settings.execution.is_live or isinstance(execution, PaperExecutionEngine))
            )

            infrastructure = await ops_guard.evaluate_infrastructure(
                snapshot,
                market_stream=market_stream,
                ack_latency_ms=last_ack_latency_ms,
                cancel_latency_ms=None,
                exchange_state_aligned=exchange_state_aligned,
            )

            risk_snap = risk.snapshot(1 if mom_pos else 0)
            if risk_snap.blocked:
                # Holding an open momentum position implies max_open_positions is saturated; that only blocks *new* entries.
                if mom_pos and risk_snap.reason == "max_open_positions":
                    logger.debug("momentum: risk blocked reason=%s (new entries only)", risk_snap.reason)
                else:
                    logger.warning("momentum: risk blocked reason=%s", risk_snap.reason)

            if mom_pos:
                # Evaluate exit on book + last trade (see MomentumStrategy.evaluate_exit_signal); posting still requires inventory.
                min_sellable = float(market.min_order_size or 0.0)
                sellable_filled = float(mom_pos.filled_size or 0.0)

                # No inventory yet (entry still pending or unfilled): skip exit checks and exit posting.
                if sellable_filled <= 0.0:
                    # Protect against stuck entries: if market moves into stop-loss territory or entry is stale,
                    # cancel the unfilled entry order and release the position.
                    should_cancel_entry = False
                    cancel_reason = ""
                    should_exit_unfilled, exit_reason_unfilled = momentum.evaluate_exit(snapshot)
                    if should_exit_unfilled and exit_reason_unfilled == "stop_loss":
                        should_cancel_entry = True
                        cancel_reason = "entry_unfilled_stop_signal"
                    else:
                        stale_setting = float(settings.execution.entry_stale_order_seconds or 0)
                        age_sec = max(0.0, (utc_now() - mom_pos.entry_timestamp).total_seconds())
                        stale_after = max(stale_setting, 8.0) if stale_setting > 0 else 0.0
                        if stale_after > 0.0 and age_sec >= stale_after:
                            should_cancel_entry = True
                            cancel_reason = f"entry_unfilled_stale_{age_sec:.1f}s"

                    if should_cancel_entry and mom_pos.entry_order_id:
                        canceled = False
                        try:
                            await execution.cancel_order(mom_pos.entry_order_id)
                            canceled = True
                        except Exception as exc:
                            logger.warning(
                                "momentum ENTRY CANCEL FAILED order_id=%s reason=%s error=%s",
                                mom_pos.entry_order_id,
                                cancel_reason,
                                str(exc),
                            )

                        if canceled:
                            logger.warning(
                                "momentum ENTRY CANCELED order_id=%s reason=%s side=%s",
                                mom_pos.entry_order_id,
                                cancel_reason,
                                mom_pos.side,
                            )
                            momentum.broker.close_position(mom_pos.position_id)
                            traded_market_ids.discard(market.market_id)

                    await asyncio.sleep(settings.loop_interval_seconds)
                    continue

                should_exit, exit_reason = momentum.evaluate_exit(snapshot)
                held_side = snapshot.up if mom_pos.side == "YES" else snapshot.down
                held_book = held_side.book
                hb = held_book.best_bid
                hl = held_side.recent_price
                bid_f = float(hb) if hb is not None else float("nan")
                last_f = float(hl) if hl is not None else float("nan")
                high_ref = (
                    max(bid_f, last_f)
                    if hb is not None and hl is not None
                    else (bid_f if hb is not None else last_f)
                )
                can_post_exit = sellable_filled >= min_sellable
                if should_exit and exit_reason and not can_post_exit:
                    if (
                        not last_exit_deferred_log_monotonic
                        or loop_time - last_exit_deferred_log_monotonic >= 15.0
                    ):
                        last_exit_deferred_log_monotonic = loop_time
                        logger.info(
                            "momentum EXIT DEFERRED reason=%s waiting_for_fill filled_size=%.4f min_order_size=%.4f side=%s best_bid=%s recent=%s high_ref=%.4f",
                            exit_reason,
                            sellable_filled,
                            min_sellable,
                            mom_pos.side,
                            f"{bid_f:.4f}" if hb is not None else "none",
                            f"{last_f:.4f}" if hl is not None else "none",
                            high_ref,
                        )
                if should_exit and exit_reason and can_post_exit:
                    held = held_book
                    logger.debug(
                        "momentum: EXIT TRIGGERED reason=%s side=%s best_bid=%.6f recent=%.6f target_range=[%.2f,%.2f] stop_range=[%.2f,%.2f]",
                        exit_reason,
                        mom_pos.side,
                        held.best_bid or 0.0,
                        held_side.recent_price or 0.0,
                        settings.momentum_strategy.target_exit_range_min,
                        settings.momentum_strategy.target_exit_range_max,
                        settings.momentum_strategy.stop_loss_range_min,
                        settings.momentum_strategy.stop_loss_range_max,
                    )
                    if settings.execution.is_live and not isinstance(execution, PaperExecutionEngine):
                        if not mom_pos.exit_order_id:
                            # Avoid retry-spamming exits on repeated API failures.
                            if (
                                last_exit_attempt_monotonic
                                and loop_time - last_exit_attempt_monotonic
                                < max(settings.execution.cancel_replace_cooldown_seconds, 2.0)
                            ):
                                pass
                            else:
                                exit_px = held.best_bid
                                if exit_px is None:
                                    pass
                                else:
                                    # Take-profit: limit inside target band. Stop: limit inside stop band.
                                    # Stop uses aggressive order type; no extra slippage multiplier (bands define price).
                                    if exit_reason == "target_hit":
                                        tmin = float(settings.momentum_strategy.target_exit_range_min)
                                        tmax = float(settings.momentum_strategy.target_exit_range_max)
                                        bb = float(held.best_bid or 0.0)
                                        # Keep the limit inside [tmin, tmax]. Do not pull down to best_bid below the
                                        # band — that posted "take profit" sells at e.g. 0.82 while target is 0.92+.
                                        # If bid < tmin, post at tmin (passive/maker until the book reaches the band).
                                        exit_px = min(max(bb, tmin), tmax)
                                    # Stop-loss: always post inside [STOP_LOSS_RANGE_MIN, STOP_LOSS_RANGE_MAX].
                                    # Never use raw best_bid below the band (illiquid/stale books produced 0.01 sells).
                                    if exit_reason == "stop_loss":
                                        sl_min = float(settings.momentum_strategy.stop_loss_range_min)
                                        sl_max = float(settings.momentum_strategy.stop_loss_range_max)
                                        bb = float(held.best_bid or sl_min)
                                        exit_px = min(max(bb, sl_min), sl_max)
                                    logger.debug(
                                        "momentum exit pricing reason=%s best_bid=%.6f target_band=[%.2f,%.2f] stop_band=[%.2f,%.2f] chosen_px=%.6f",
                                        exit_reason,
                                        held.best_bid or 0.0,
                                        settings.momentum_strategy.target_exit_range_min,
                                        settings.momentum_strategy.target_exit_range_max,
                                        settings.momentum_strategy.stop_loss_range_min,
                                        settings.momentum_strategy.stop_loss_range_max,
                                        exit_px,
                                    )
                                    # Do not apply GUARD max_slippage_bps here: exit limits are already clamped to
                                    # TARGET_EXIT_* / STOP_LOSS_* bands; extra slippage skewed stops without helping.
                                    exit_px = _momentum_round_tick(exit_px, market.tick_size)
                                    # Exit uses actual filled shares (can be partial).
                                    sell_size = max(float(mom_pos.filled_size or 0.0), 0.0)
                                    if sell_size > 0:
                                        token_id = (
                                            market.up_token_id if mom_pos.side == "YES" else market.down_token_id
                                        )
                                        try:
                                            await execution.update_token_balance_allowance(token_id)
                                        except Exception as exc:
                                            logger.debug(
                                                "momentum exit: update_token_balance_allowance skipped: %s",
                                                exc,
                                            )
                                        try:
                                            tok_bal = await execution.get_token_balance_allowance(token_id)
                                        except Exception:
                                            tok_bal = {}
                                        if not isinstance(tok_bal, dict) or not tok_bal:
                                            logger.warning(
                                                "momentum EXIT SKIPPED token_balance_unavailable side=%s price=%.4f requested=%.4f",
                                                mom_pos.side,
                                                exit_px,
                                                float(sell_size or 0.0),
                                            )
                                            last_exit_attempt_monotonic = loop_time
                                            sell_size = 0.0
                                        else:
                                            available_shares = _extract_available_shares(tok_bal)
                                            # Hard clamp: never attempt to sell more shares than balance/allowance.
                                            sell_size = min(sell_size, max(available_shares, 0.0))
                                            sell_size = _clob_round_down_order_size(sell_size)

                                        if sell_size >= market.min_order_size:
                                            logger.debug(
                                                "momentum order status=preparing_exit side=%s price=%.4f size=%.4f reason=%s",
                                                mom_pos.side,
                                                exit_px,
                                                sell_size,
                                                exit_reason,
                                            )
                                            exit_order_type = (
                                                settings.execution.aggressive_order_type
                                                if exit_reason == "stop_loss"
                                                else settings.execution.passive_order_type
                                            )
                                            exit_expires_at = None
                                            if exit_order_type == "GTD":
                                                desired_expiry = snapshot.captured_at + timedelta(
                                                    seconds=max(settings.execution.passive_order_ttl_seconds, 90)
                                                )
                                                candidate_expiry = _passive_expiry(
                                                    snapshot,
                                                    desired_expiry,
                                                    settings,
                                                )
                                                min_valid_expiry = snapshot.captured_at + timedelta(seconds=61)
                                                if candidate_expiry > min_valid_expiry:
                                                    exit_expires_at = candidate_expiry
                                                else:
                                                    # Near expiry, GTD can be rejected by CLOB security threshold.
                                                    # Fall back to GTC so target exits can still be posted.
                                                    exit_order_type = "GTC"
                                            intent = OrderIntent(
                                                token_id=market.up_token_id if mom_pos.side == "YES" else market.down_token_id,
                                                side="SELL",
                                                price=exit_px,
                                                size=sell_size,
                                                post_only=False,
                                                reason=f"momentum_{exit_reason}",
                                                order_type=exit_order_type,
                                                expires_at=exit_expires_at,
                                                client_order_id=_client_order_id("mom-exit"),
                                            )
                                            # POST ORDER EXIT (momentum live)
                                            report = None
                                            try:
                                                report = await execution.place_limit_order(intent)
                                            except ExecutionError as exc:
                                                err_msg = str(exc)
                                                if (
                                                    exit_reason == "stop_loss"
                                                    and _is_fak_no_match_error(err_msg)
                                                ):
                                                    logger.warning(
                                                        "momentum stop-loss FAK had no match; retrying as GTC side=%s price=%.4f size=%.2f",
                                                        mom_pos.side,
                                                        exit_px,
                                                        sell_size,
                                                    )
                                                    fallback_intent = OrderIntent(
                                                        token_id=intent.token_id,
                                                        side=intent.side,
                                                        price=intent.price,
                                                        size=intent.size,
                                                        post_only=intent.post_only,
                                                        reason=intent.reason,
                                                        order_type="GTC",
                                                        expires_at=None,
                                                        client_order_id=_client_order_id("mom-exit"),
                                                    )
                                                    try:
                                                        report = await execution.place_limit_order(fallback_intent)
                                                        exit_order_type = "GTC"
                                                    except ExecutionError as retry_exc:
                                                        last_exit_attempt_monotonic = loop_time
                                                        logger.warning(
                                                            "momentum EXIT POST FAILED reason=%s side=%s price=%.4f size=%.2f error=%s retry_error=%s",
                                                            exit_reason,
                                                            mom_pos.side,
                                                            exit_px,
                                                            sell_size,
                                                            err_msg,
                                                            str(retry_exc),
                                                        )
                                                else:
                                                    last_exit_attempt_monotonic = loop_time
                                                    logger.warning(
                                                        "momentum EXIT POST FAILED reason=%s side=%s price=%.4f size=%.2f error=%s",
                                                        exit_reason,
                                                        mom_pos.side,
                                                        exit_px,
                                                        sell_size,
                                                        err_msg,
                                                    )

                                            if report is not None:
                                                last_exit_attempt_monotonic = loop_time
                                                last_ack_latency_ms = _latency_from_report(report)
                                                journal.log_order(report)
                                                mom_pos.exit_order_id = report.order_id
                                                mom_pos.exit_order_reason = exit_reason
                                                logger.info(
                                                    "momentum EXIT POSTED order_id=%s reason=%s side=%s limit_price=%.4f held_best_bid=%s size=%.2f target_band=[%.2f,%.2f] stop_band=[%.2f,%.2f]",
                                                    report.order_id,
                                                    exit_reason,
                                                    mom_pos.side,
                                                    exit_px,
                                                    f"{float(held.best_bid):.4f}"
                                                    if held.best_bid is not None
                                                    else "none",
                                                    sell_size,
                                                    settings.momentum_strategy.target_exit_range_min,
                                                    settings.momentum_strategy.target_exit_range_max,
                                                    settings.momentum_strategy.stop_loss_range_min,
                                                    settings.momentum_strategy.stop_loss_range_max,
                                                )
                                        else:
                                            logger.warning(
                                                "momentum EXIT SKIPPED insufficient_shares side=%s price=%.4f requested=%.4f available=%.4f min_order_size=%.4f",
                                                mom_pos.side,
                                                exit_px,
                                                float(mom_pos.filled_size or 0.0),
                                                float(sell_size or 0.0),
                                                float(market.min_order_size or 0.0),
                                            )
                                            last_exit_attempt_monotonic = loop_time
                        else:
                            logger.debug(
                                "momentum order status=exit_pending order_id=%s side=%s reason=%s",
                                mom_pos.exit_order_id,
                                mom_pos.side,
                                exit_reason,
                            )
                            if (
                                last_exit_fill_poll_monotonic
                                and loop_time - last_exit_fill_poll_monotonic < 2.0
                            ):
                                await asyncio.sleep(settings.loop_interval_seconds)
                                continue
                            last_exit_fill_poll_monotonic = loop_time

                            # If the exit order was cancelled/rejected/expired, clear it and allow a repost.
                            try:
                                payload = await execution.get_order(mom_pos.exit_order_id)
                                status = str(payload.get("status") or payload.get("state") or "").lower()
                            except Exception:
                                payload = {}
                                status = ""

                            if status in {"canceled", "cancelled", "rejected", "expired", "failed"}:
                                logger.warning(
                                    "momentum exit order no longer working order_id=%s status=%s; clearing for repost",
                                    mom_pos.exit_order_id,
                                    status or "unknown",
                                )
                                mom_pos.exit_order_id = None
                                mom_pos.exit_order_reason = None
                                last_exit_attempt_monotonic = loop_time
                                continue

                            # If stop-loss/forced-exit is urgent and order is stale, cancel to allow repost.
                            if exit_reason == "stop_loss" and status in {"live", "open", "pending"}:
                                created_raw = (
                                    payload.get("created_at")
                                    or payload.get("createdAt")
                                    or payload.get("timestamp")
                                    or payload.get("time")
                                )
                                age_sec = 0.0
                                try:
                                    if created_raw:
                                        created_dt = to_utc_datetime(str(created_raw)) or utc_now()
                                        age_sec = max(0.0, (utc_now() - created_dt).total_seconds())
                                except Exception:
                                    age_sec = 0.0
                                if age_sec >= float(settings.execution.stale_order_seconds or 8):
                                    try:
                                        await execution.cancel_order(mom_pos.exit_order_id)
                                    except Exception:
                                        pass
                                    logger.warning(
                                        "momentum exit order cancelled as stale order_id=%s age_sec=%.1f",
                                        mom_pos.exit_order_id,
                                        age_sec,
                                    )
                                    mom_pos.exit_order_id = None
                                    mom_pos.exit_order_reason = None
                                    last_exit_attempt_monotonic = loop_time
                                    continue

                            fill_px = _filled_price_from_order_payload(payload, mom_pos.entry_executable_price)
                            if fill_px is not None:
                                close_reason = mom_pos.exit_order_reason or exit_reason
                                in_band, expected = _momentum_fill_in_expected_band(
                                    settings,
                                    phase="exit",
                                    fill_price=float(fill_px),
                                    exit_reason=close_reason,
                                )
                                if not in_band:
                                    logger.error(
                                        "momentum EXIT FILL RANGE VIOLATION reason=%s side=%s fill_price=%.4f expected=%s",
                                        close_reason,
                                        mom_pos.side,
                                        float(fill_px),
                                        expected,
                                    )
                                rec = momentum.execute_exit(
                                    snapshot,
                                    close_reason,
                                    live_exit_price=fill_px,
                                )
                                if rec is not None:
                                    pnl = rec.realized_pnl_usd if rec.realized_pnl_usd is not None else 0.0
                                    risk.record_closed_trade(pnl)
                                    logger.debug("momentum: closed pnl=%.4f", pnl)
                    else:
                        rec = momentum.execute_exit(snapshot, exit_reason)
                        if rec is not None:
                            pnl = rec.realized_pnl_usd if rec.realized_pnl_usd is not None else 0.0
                            risk.record_closed_trade(pnl)

            elif not mom_pos:
                ms = settings.momentum_strategy
                up_last = snapshot.up.recent_price
                down_last = snapshot.down.recent_price
                up_ask = snapshot.up.book.best_ask
                down_ask = snapshot.down.book.best_ask
                # Signal eligibility is based on recent_price: it reflects the last traded level
                # and is stabler than a momentarily-missing or spiked best_ask.
                # best_ask is validated just before posting to prevent out-of-band fills.
                yes_ok = up_last is not None and ms.entry_range_min <= up_last <= ms.entry_range_max
                no_ok = down_last is not None and ms.entry_range_min <= down_last <= ms.entry_range_max
                if market:
                    allowed, deny_reason = _momentum_market_allows_single_trade(
                        market_id=market.market_id,
                        traded_market_ids=traded_market_ids,
                        open_orders=open_orders,
                        entered_markets_file=entered_markets_file,
                    )
                    if not allowed:
                        logger.debug(
                            "momentum ENTRY SKIPPED reason=%s market_id=%s slug=%s",
                            deny_reason,
                            market.market_id,
                            market.slug,
                        )
                        await asyncio.sleep(settings.loop_interval_seconds)
                        continue
                if loop_time - last_entry_check_monotonic >= 3.0:
                    last_entry_check_monotonic = loop_time
                    logger.info(
                        "ENTRY CHECK up_last=%.6f down_last=%.6f up_ask=%s down_ask=%s range=[%.2f,%.2f] yes_ok=%s no_ok=%s",
                        up_last or 0.0,
                        down_last or 0.0,
                        f"{up_ask:.4f}" if up_ask is not None else "none",
                        f"{down_ask:.4f}" if down_ask is not None else "none",
                        ms.entry_range_min,
                        ms.entry_range_max,
                        yes_ok,
                        no_ok,
                    )
                if not (yes_ok or no_ok):
                    await asyncio.sleep(settings.loop_interval_seconds)
                    continue

                if loop_time - last_entry_attempt_monotonic < 3.0:
                    await asyncio.sleep(settings.loop_interval_seconds)
                    continue
                last_entry_attempt_monotonic = loop_time

                if yes_ok and not no_ok:
                    side = "YES"
                elif no_ok and not yes_ok:
                    side = "NO"
                else:
                    # Both in-range: pick the tighter spread as a tie-breaker.
                    yes_spread = snapshot.up.book.spread if snapshot.up.book.spread is not None else float("inf")
                    no_spread = snapshot.down.book.spread if snapshot.down.book.spread is not None else float("inf")
                    side = "YES" if yes_spread <= no_spread else "NO"

                last_px = up_last if side == "YES" else down_last
                logger.info(
                    "momentum: ENTRY TRIGGERED side=%s up_last=%.6f down_last=%.6f last=%.6f entry_range=[%.2f,%.2f] yes_ok=%s no_ok=%s",
                    side,
                    up_last or 0.0,
                    down_last or 0.0,
                    last_px or 0.0,
                    ms.entry_range_min,
                    ms.entry_range_max,
                    yes_ok,
                    no_ok,
                )
                label = _momentum_side_to_label(side)
                book = snapshot.up.book if side == "YES" else snapshot.down.book
                if last_px is None:
                    logger.warning("momentum ENTRY POST FAILED reason=missing_last_price side=%s", side)
                    await asyncio.sleep(settings.loop_interval_seconds)
                    continue

                # Guard: block only anomalously low asks below range_min (e.g. 0.68).
                # If ask is above range_max, we can still place a resting buy inside range.
                actual_ask = book.best_ask
                if actual_ask is not None and actual_ask < ms.entry_range_min:
                    logger.warning(
                        "momentum ENTRY POST FAILED reason=best_ask_below_entry_range side=%s"
                        " best_ask=%.4f recent_price=%.4f entry_range=[%.2f,%.2f]",
                        side,
                        actual_ask,
                        last_px,
                        ms.entry_range_min,
                        ms.entry_range_max,
                    )
                    await asyncio.sleep(settings.loop_interval_seconds)
                    continue

                if risk_snap.blocked and not restrictions_bypassed:
                    logger.warning(
                        "momentum ENTRY POST FAILED reason=risk_blocked side=%s risk_reason=%s",
                        side,
                        risk_snap.reason,
                    )
                    await asyncio.sleep(settings.loop_interval_seconds)
                    continue
                if infrastructure.degraded and not restrictions_bypassed and not settings.guard.skip_infrastructure_checks:
                    logger.warning(
                        "momentum ENTRY POST FAILED reason=infrastructure_degraded side=%s infra_reasons=%s heartbeat_ok=%s heartbeat_error=%s",
                        side,
                        ",".join(infrastructure.reasons) if infrastructure.reasons else "unknown",
                        heartbeat_ok,
                        last_heartbeat_error or "none",
                    )
                    await asyncio.sleep(settings.loop_interval_seconds)
                    continue
                # If ask is in-range use it; if ask is above range, price from recent signal so order rests.
                # If ask is missing, also use recent signal.
                if actual_ask is not None and actual_ask <= ms.entry_range_max:
                    price_basis = actual_ask
                else:
                    price_basis = last_px
                desired = min(max(price_basis, ms.entry_range_min), ms.entry_range_max)
                entry_price = _momentum_round_tick(desired, market.tick_size)
                size = _momentum_entry_size(settings, risk, market, entry_price)
                if size <= 0:
                    cap_shares = settings.momentum_strategy.max_position_usd / max(entry_price, 0.01)
                    try:
                        buffer_shares = float(os.getenv("MOMENTUM_MIN_EXIT_BUFFER_SHARES", "1.0"))
                    except Exception:
                        buffer_shares = 1.0
                    min_enter_shares = market.min_order_size + buffer_shares
                    logger.warning(
                        "momentum ENTRY POST FAILED reason=size_zero side=%s entry_price=%.4f max_position_usd=%.2f cap_shares=%.2f min_enter_shares=%.2f market_min_size=%.2f",
                        side,
                        entry_price,
                        ms.max_position_usd,
                        cap_shares,
                        min_enter_shares,
                        market.min_order_size,
                    )
                    await asyncio.sleep(settings.loop_interval_seconds)
                    continue

                gate = ops_guard.evaluate_momentum_entry(
                    snapshot,
                    buy_label=label,
                    entry_price=entry_price,
                    size=size,
                    infrastructure=infrastructure,
                    has_open_order=bool(open_orders),
                    min_seconds_to_expiry=settings.momentum_strategy.min_entry_seconds_to_expiry,
                    ignore_spread=settings.momentum_strategy.ignore_spread,
                )
                risk_gate = risk.assess_entry(
                    market_id=market.market_id,
                    side=label,
                    size=size,
                    entry_price=entry_price,
                    open_position=None,
                    infrastructure=infrastructure,
                )
                if restrictions_bypassed and (risk_snap.blocked or not gate.allowed or risk_gate.blocked):
                    reason = gate.reason or risk_gate.reason or risk_snap.reason or "momentum_gate_failed"
                    key = (market.market_id, reason)
                    if key != last_skip_log:
                        last_skip_log = key
                        logger.warning(
                            "momentum restriction bypass active side=%s market=%s baseline_risk=%s gate_reason=%s risk_reason=%s gate_details=%s",
                            side,
                            market.slug,
                            risk_snap.reason or "none",
                            gate.reason or "none",
                            risk_gate.reason or "none",
                            gate.details,
                        )
                elif not gate.allowed or risk_gate.blocked:
                    reason = gate.reason or risk_gate.reason or "momentum_gate_failed"
                    key = (market.market_id, reason)
                    if key != last_skip_log:
                        last_skip_log = key
                        logger.warning(
                            "momentum ENTRY POST FAILED reason=%s side=%s market=%s gate_details=%s",
                            reason,
                            side,
                            market.slug,
                            gate.details,
                        )
                    await asyncio.sleep(settings.loop_interval_seconds)
                    continue

                synth = _momentum_synthetic_signal(settings, snapshot, side, entry_price, size)
                journal.log_signal(synth)
                journal.log_snapshot(_snapshot_payload(snapshot, spot_snapshot.price, infrastructure, None))

                if settings.execution.is_live and not isinstance(execution, PaperExecutionEngine):
                    pos = MomentumPosition(
                        position_id=str(uuid.uuid4()),
                        market_id=market.market_id,
                        side=side,
                        size=size,
                        entry_executable_price=entry_price,
                        entry_price_target=ms.target_exit_range_min,
                        entry_stop_loss=ms.stop_loss_range_max,
                        entry_timestamp=snapshot.captured_at,
                        seconds_to_expiry_at_entry=snapshot.market.seconds_to_expiry or 0.0,
                        spread_at_entry=book.spread,
                        price_to_beat_at_entry=None,
                        btc_spot_at_entry=spot_snapshot.price,
                        chainlink_ref_at_entry=None,
                        entry_reason=f"last_in_range_{last_px:.4f}",
                    )
                    logger.info(
                        "momentum order status=preparing_entry side=%s token=%s price=%.4f size=%.4f entry_range=[%.2f,%.2f] target_range=[%.2f,%.2f] stop_range=[%.2f,%.2f]",
                        side,
                        synth.token_id,
                        entry_price,
                        size,
                        ms.entry_range_min,
                        ms.entry_range_max,
                        ms.target_exit_range_min,
                        ms.target_exit_range_max,
                        ms.stop_loss_range_min,
                        ms.stop_loss_range_max,
                    )
                    intent = OrderIntent(
                        token_id=synth.token_id,
                        side="BUY",
                        price=entry_price,
                        size=size,
                        # Keep momentum entries maker-only so fills happen at the posted range price,
                        # not at transient out-of-band prices due taker crossing.
                        post_only=True,
                        reason=synth.thesis,
                        order_type="GTC",
                        expires_at=None,
                        client_order_id=_client_order_id("mom-entry"),
                    )
                    # POST ORDER ENTRY (momentum live)
                    try:
                        report = await execution.place_limit_order(intent)
                    except ExecutionError as exc:
                        logger.warning(
                            "momentum ENTRY POST FAILED side=%s token=%s price=%.4f size=%.2f error=%s",
                            side,
                            synth.token_id,
                            entry_price,
                            size,
                            str(exc),
                        )
                    else:
                        last_ack_latency_ms = _latency_from_report(report)
                        journal.log_order(report)
                        pos.entry_timestamp = report.acknowledged_at or report.created_at or utc_now()
                        pos.entry_order_id = report.order_id
                        momentum.broker.record_position(pos)
                        logger.info(
                            "momentum ENTRY POSTED order_id=%s side=%s price=%.4f size=%.2f up_last=%.6f down_last=%.6f entry_range=[%.2f,%.2f] target_range=[%.2f,%.2f] stop_range=[%.2f,%.2f]",
                            report.order_id,
                            side,
                            entry_price,
                            size,
                            up_last or 0.0,
                            down_last or 0.0,
                            ms.entry_range_min,
                            ms.entry_range_max,
                            ms.target_exit_range_min,
                            ms.target_exit_range_max,
                            ms.stop_loss_range_min,
                            ms.stop_loss_range_max,
                        )
                        if report.filled_size and report.filled_size > 0:
                            try:
                                was_filled = bool(pos.filled)
                                await _momentum_sync_entry_fill(execution, pos)
                                if (not was_filled) and pos.filled:
                                    if pos.avg_fill_price is not None:
                                        in_band, expected = _momentum_fill_in_expected_band(
                                            settings,
                                            phase="entry",
                                            fill_price=float(pos.avg_fill_price),
                                        )
                                        if not in_band:
                                            logger.error(
                                                "momentum ENTRY FILL RANGE VIOLATION side=%s fill_price=%.4f expected=%s",
                                                pos.side,
                                                float(pos.avg_fill_price),
                                                expected,
                                            )
                                    traded_market_ids.add(market.market_id)
                                    _persist_entered_market(entered_markets_file, market.market_id)
                            except ExecutionError as exc:
                                if (
                                    not last_order_sync_error_monotonic
                                    or loop_time - last_order_sync_error_monotonic >= 10.0
                                ):
                                    last_order_sync_error_monotonic = loop_time
                                    logger.warning(
                                        "momentum entry fill sync failed order_id=%s error=%s",
                                        pos.entry_order_id,
                                        str(exc),
                                    )
                else:
                    momentum.try_entry(snapshot, side, size)

            await asyncio.sleep(settings.loop_interval_seconds)
    finally:
        try:
            await market_stream.stop()
        except Exception:
            pass
        try:
            await ops_guard.close()
        except Exception:
            pass
        if settings.execution.is_live:
            try:
                await execution.cancel_all()
            except Exception:
                pass
        await discovery.close()
        await orderbook.close()
        await spot.close()
        await execution.close()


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


def main() -> None:
    asyncio.run(run())


if __name__ == "__main__":
    main()
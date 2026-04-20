from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Sequence
from datetime import datetime, timezone
from typing import Any

import websockets

from .config import ApiSettings
from .http import AsyncJsonClient
from .models import (
    DiscoveredMarket,
    MarketSnapshot,
    normalize_iso_datetime,
    OrderBookLevel,
    OrderBookSnapshot,
    TokenMarketState,
)


class PolymarketOrderBookClient:
    def __init__(self, api_settings: ApiSettings) -> None:
        self._client = AsyncJsonClient(
            base_url=api_settings.clob_api_url,
            timeout_seconds=api_settings.timeout_seconds,
            retry_attempts=api_settings.retry_attempts,
            retry_backoff_seconds=api_settings.retry_backoff_seconds,
        )
        self.ws_url = api_settings.clob_ws_url
        self._ws_top_of_book: dict[str, dict[str, Any]] = {}

    async def close(self) -> None:
        await self._client.close()

    async def get_order_book(self, token_id: str) -> OrderBookSnapshot:
        raw = await self._client.get("/book", params={"token_id": token_id})
        book = _parse_order_book(token_id, raw)
        return self._apply_ws_cache(book)

    async def get_midpoint(self, token_id: str) -> float | None:
        raw = await self._client.get("/midpoint", params={"token_id": token_id})
        return _extract_numeric_value(raw)

    async def get_spread(self, token_id: str) -> float | None:
        raw = await self._client.get("/spread", params={"token_id": token_id})
        return _extract_numeric_value(raw)

    async def get_price(self, token_id: str, side: str) -> float | None:
        raw = await self._client.get("/price", params={"token_id": token_id, "side": side})
        return _extract_numeric_value(raw)

    async def get_recent_prices(self, token_ids: Sequence[str]) -> dict[str, tuple[float, datetime | None]]:
        body = [{"token_id": token_id} for token_id in token_ids]
        raw = await self._client.post("/last-trades-prices", json_body=body)
        results: dict[str, tuple[float, datetime | None]] = {}

        if isinstance(raw, list):
            for item in raw:
                token_id = str(item.get("token_id") or item.get("asset_id") or "")
                if not token_id:
                    continue
                price = float(item.get("price") or item.get("last_trade_price") or 0.0)
                timestamp = _parse_timestamp(item.get("timestamp"))
                results[token_id] = (price, timestamp)
        elif isinstance(raw, dict):
            for token_id, item in raw.items():
                if isinstance(item, dict):
                    price = float(item.get("price") or item.get("last_trade_price") or 0.0)
                    timestamp = _parse_timestamp(item.get("timestamp"))
                else:
                    price = float(item)
                    timestamp = None
                results[str(token_id)] = (price, timestamp)

        return results

    async def get_market_snapshot(self, market: DiscoveredMarket) -> MarketSnapshot:
        up_book, down_book, recent_prices = await _gather_market_state(self, market)
        up_recent_price, up_recent_ts = recent_prices.get(market.up_token_id, (None, None))
        down_recent_price, down_recent_ts = recent_prices.get(market.down_token_id, (None, None))
        captured_at = datetime.now(timezone.utc)
        return MarketSnapshot(
            market=market,
            up=TokenMarketState(
                label="UP",
                token_id=market.up_token_id,
                book=up_book,
                recent_price=up_recent_price,
                price_timestamp=up_recent_ts,
            ),
            down=TokenMarketState(
                label="DOWN",
                token_id=market.down_token_id,
                book=down_book,
                recent_price=down_recent_price,
                price_timestamp=down_recent_ts,
            ),
            captured_at=captured_at,
        )

    async def get_chainlink_price(self, product_id: str = "BTC-USD") -> tuple[float | None, datetime | None]:
        """
        Get BTC/USD price from Chainlink feed.
        
        TODO: Implement actual Chainlink adapter.
        For now, returns None (should be filled with real Chainlink oracle integration).
        
        Args:
            product_id: Product ID (e.g., "BTC-USD")
            
        Returns:
            (price, timestamp) or (None, None) if unavailable
        """
        # Placeholder: real implementation should query Chainlink oracle
        # Could use Pyth Network API or other on-chain price feed
        return None, None

    async def get_binance_price(self, product_id: str = "BTCUSDT") -> tuple[float | None, datetime | None]:
        """
        Get BTC/USDT price from Binance spot market.
        Used as a lead signal to gauge market direction.
        
        TODO: Implement Binance REST API integration.
        For now, returns None.
        
        Args:
            product_id: Binance product ID (e.g., "BTCUSDT")
            
        Returns:
            (price, timestamp) or (None, None) if unavailable
        """
        # Placeholder: real implementation should query Binance API
        # e.g., GET https://api.binance.com/api/v3/ticker/price?symbol=BTCUSDT
        return None, None

    # ========================================================================
    # Executable Pricing Helpers for Momentum Strategy
    # ========================================================================

    @staticmethod
    def get_executable_entry_price(book: OrderBookSnapshot) -> float | None:
        """Get executable entry price (best ask) for buying this side."""
        return book.best_ask

    @staticmethod
    def get_executable_exit_price(book: OrderBookSnapshot) -> float | None:
        """Get executable exit price (best bid) for selling this side."""
        return book.best_bid

    @staticmethod
    def get_spread(book: OrderBookSnapshot) -> float | None:
        """Get spread (best ask - best bid)."""
        return book.spread

    @staticmethod
    def get_depth_top3_usd(book: OrderBookSnapshot) -> float:
        """Calculate top 3 levels depth in USD (notional)."""
        bid_value = sum((level.price * level.size) for level in book.bids[:3])
        ask_value = sum((level.price * level.size) for level in book.asks[:3])
        return bid_value + ask_value

    @staticmethod
    def get_imbalance(book: OrderBookSnapshot) -> float | None:
        """
        Get order book imbalance.
        Positive = more bids than asks, Negative = more asks than bids.
        Range: [-1, 1]
        """
        bid_size = sum(level.size for level in book.bids[:3])
        ask_size = sum(level.size for level in book.asks[:3])
        total = bid_size + ask_size
        if total <= 0:
            return None
        return (bid_size - ask_size) / total

    @staticmethod
    def is_book_fresh(
        book: OrderBookSnapshot,
        max_staleness_ms: int = 2500,
    ) -> bool:
        """Check if book is sufficiently fresh."""
        now = datetime.now(timezone.utc)
        age_ms = (now - book.timestamp).total_seconds() * 1000
        return age_ms <= max_staleness_ms

    async def stream_market_updates(self, token_ids: Sequence[str]) -> AsyncIterator[dict[str, Any]]:
        subscription = {
            "assets_ids": list(token_ids),
            "type": "market",
            "custom_feature_enabled": True,
        }
        backoff_seconds = 1.0

        while True:
            try:
                async with websockets.connect(self.ws_url, ping_interval=20, ping_timeout=20) as websocket:
                    await websocket.send(json.dumps(subscription))
                    backoff_seconds = 1.0
                    async for message in websocket:
                        payload = json.loads(message)
                        self._ingest_ws_message(payload)
                        yield payload
            except asyncio.CancelledError:
                raise
            except Exception:
                await asyncio.sleep(backoff_seconds)
                backoff_seconds = min(backoff_seconds * 2.0, 15.0)

    def _ingest_ws_message(self, payload: Any) -> None:
        for item in _iter_ws_items(payload):
            token_id = str(
                item.get("asset_id")
                or item.get("token_id")
                or item.get("assetId")
                or item.get("tokenId")
                or ""
            )
            if not token_id:
                continue

            bid_price, bid_size = _extract_best_level(
                item.get("bids"),
                item.get("best_bid"),
                item.get("bestBid"),
                item.get("best_bid_price"),
                item.get("bestBidPrice"),
                item.get("best_bid_size"),
                item.get("bestBidSize"),
                prefer="bid",
            )
            ask_price, ask_size = _extract_best_level(
                item.get("asks"),
                item.get("best_ask"),
                item.get("bestAsk"),
                item.get("best_ask_price"),
                item.get("bestAskPrice"),
                item.get("best_ask_size"),
                item.get("bestAskSize"),
                prefer="ask",
            )
            if bid_price is None and ask_price is None:
                continue

            ts = _parse_timestamp(
                item.get("timestamp")
                or item.get("ts")
                or item.get("time")
                or item.get("updated_at")
                or item.get("updatedAt")
            ) or datetime.now(timezone.utc)
            self._ws_top_of_book[token_id] = {
                "timestamp": ts,
                "best_bid": bid_price,
                "best_bid_size": bid_size,
                "best_ask": ask_price,
                "best_ask_size": ask_size,
            }

    def _apply_ws_cache(self, book: OrderBookSnapshot) -> OrderBookSnapshot:
        cached = self._ws_top_of_book.get(book.token_id)
        if not cached:
            return book
        cached_ts = cached.get("timestamp")
        if not isinstance(cached_ts, datetime):
            return book
        # Ignore stale cache and prefer freshest data.
        if (datetime.now(timezone.utc) - cached_ts).total_seconds() > 10:
            return book
        if cached_ts < book.timestamp:
            return book

        bid = cached.get("best_bid")
        bid_size = float(cached.get("best_bid_size") or 0.0)
        ask = cached.get("best_ask")
        ask_size = float(cached.get("best_ask_size") or 0.0)

        bids = list(book.bids)
        asks = list(book.asks)
        if bid is not None:
            bids = [OrderBookLevel(price=float(bid), size=max(bid_size, 0.0)), *bids[1:]] if bids else [
                OrderBookLevel(price=float(bid), size=max(bid_size, 0.0))
            ]
        if ask is not None:
            asks = [OrderBookLevel(price=float(ask), size=max(ask_size, 0.0)), *asks[1:]] if asks else [
                OrderBookLevel(price=float(ask), size=max(ask_size, 0.0))
            ]

        return OrderBookSnapshot(
            token_id=book.token_id,
            market_id=book.market_id,
            timestamp=cached_ts,
            bids=bids,
            asks=asks,
            last_trade_price=book.last_trade_price,
            tick_size=book.tick_size,
            min_order_size=book.min_order_size,
            neg_risk=book.neg_risk,
        )


async def _gather_market_state(
    client: PolymarketOrderBookClient,
    market: DiscoveredMarket,
) -> tuple[OrderBookSnapshot, OrderBookSnapshot, dict[str, tuple[float, datetime | None]]]:
    up_book_task = asyncio.create_task(client.get_order_book(market.up_token_id))
    down_book_task = asyncio.create_task(client.get_order_book(market.down_token_id))
    prices_task = asyncio.create_task(
        client.get_recent_prices([market.up_token_id, market.down_token_id])
    )
    up_book, down_book, recent_prices = await asyncio.gather(up_book_task, down_book_task, prices_task)
    return up_book, down_book, recent_prices


def _parse_order_book(token_id: str, raw: dict[str, Any]) -> OrderBookSnapshot:
    return OrderBookSnapshot(
        token_id=token_id,
        market_id=str(raw.get("market") or ""),
        timestamp=_parse_timestamp(raw.get("timestamp")) or datetime.now(timezone.utc),
        bids=[_parse_level(item) for item in raw.get("bids") or []],
        asks=[_parse_level(item) for item in raw.get("asks") or []],
        last_trade_price=_extract_float(raw.get("last_trade_price")),
        tick_size=float(raw.get("tick_size") or 0.01),
        min_order_size=float(raw.get("min_order_size") or 5.0),
        neg_risk=bool(raw.get("neg_risk") or False),
    )


def _parse_level(raw: dict[str, Any]) -> OrderBookLevel:
    return OrderBookLevel(price=float(raw.get("price") or 0.0), size=float(raw.get("size") or 0.0))


def _parse_timestamp(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        if value > 10_000_000_000:
            return datetime.fromtimestamp(value / 1000.0, tz=timezone.utc)
        return datetime.fromtimestamp(value, tz=timezone.utc)
    raw = str(value)
    if raw.isdigit():
        return _parse_timestamp(int(raw))
    return datetime.fromisoformat(normalize_iso_datetime(raw)).astimezone(timezone.utc)


def _extract_numeric_value(raw: Any) -> float | None:
    if raw is None:
        return None
    if isinstance(raw, (float, int, str)):
        return float(raw)
    if isinstance(raw, dict):
        for key in ("value", "mid", "midpoint", "spread", "price"):
            if key in raw:
                return float(raw[key])
    return None


def _extract_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    return float(value)


def _iter_ws_items(payload: Any) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    queue: list[Any] = [payload]
    while queue:
        current = queue.pop(0)
        if isinstance(current, list):
            queue.extend(current)
            continue
        if not isinstance(current, dict):
            continue

        has_book_shape = (
            ("bids" in current or "asks" in current)
            and any(k in current for k in ("asset_id", "token_id", "assetId", "tokenId"))
        )
        if has_book_shape:
            items.append(current)

        for key in (
            "data",
            "book",
            "books",
            "event",
            "events",
            "market",
            "markets",
            "update",
            "updates",
            "changes",
        ):
            if key in current:
                queue.append(current[key])
    return items


def _extract_best_level(
    raw_levels: Any,
    direct_price_a: Any,
    direct_price_b: Any,
    direct_price_c: Any,
    direct_price_d: Any,
    direct_size_a: Any,
    direct_size_b: Any,
    *,
    prefer: str,
) -> tuple[float | None, float]:
    direct_price = (
        _extract_float(direct_price_a)
        or _extract_float(direct_price_b)
        or _extract_float(direct_price_c)
        or _extract_float(direct_price_d)
    )
    direct_size = _extract_float(direct_size_a) or _extract_float(direct_size_b) or 0.0
    if direct_price is not None:
        return direct_price, max(direct_size, 0.0)

    levels: list[tuple[float, float]] = []
    if isinstance(raw_levels, list):
        for level in raw_levels:
            if isinstance(level, dict):
                price = _extract_float(level.get("price"))
                size = _extract_float(level.get("size")) or 0.0
                if price is not None:
                    levels.append((price, max(size, 0.0)))
            elif isinstance(level, (list, tuple)) and len(level) >= 2:
                price = _extract_float(level[0])
                size = _extract_float(level[1]) or 0.0
                if price is not None:
                    levels.append((price, max(size, 0.0)))
    if not levels:
        return None, 0.0

    if prefer == "bid":
        return max(levels, key=lambda x: x[0])
    return min(levels, key=lambda x: x[0])

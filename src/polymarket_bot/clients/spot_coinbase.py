from __future__ import annotations

from collections import deque
from collections.abc import Sequence
from datetime import datetime, timezone

from ..config import ApiSettings
from ..http import AsyncJsonClient
from ..models import SpotSnapshot, SpotTick, normalize_iso_datetime


class CoinbaseSpotClient:
    def __init__(self, api_settings: ApiSettings) -> None:
        self.product_id = api_settings.spot_product_id
        self._client = AsyncJsonClient(
            base_url=api_settings.spot_rest_url,
            timeout_seconds=api_settings.timeout_seconds,
            retry_attempts=api_settings.retry_attempts,
            retry_backoff_seconds=api_settings.retry_backoff_seconds,
            default_headers={"User-Agent": "polymarket-btc-bot/0.1"},
        )
        self.samples: deque[SpotTick] = deque(maxlen=600)

    async def close(self) -> None:
        await self._client.close()

    async def get_snapshot(self) -> SpotSnapshot:
        payload = await self._client.get(f"/products/{self.product_id}/ticker")
        price = float(payload["price"])
        bid = float(payload["bid"]) if payload.get("bid") else None
        ask = float(payload["ask"]) if payload.get("ask") else None
        timestamp = _parse_coinbase_time(payload.get("time"))
        tick = SpotTick(price=price, timestamp=timestamp)
        self.samples.append(tick)
        return SpotSnapshot(
            product_id=self.product_id,
            price=price,
            bid=bid,
            ask=ask,
            timestamp=timestamp,
        )

    def recent_samples(self) -> Sequence[SpotTick]:
        return tuple(self.samples)


def _parse_coinbase_time(value: str | None) -> datetime:
    if not value:
        return datetime.now(timezone.utc)
    return datetime.fromisoformat(normalize_iso_datetime(value)).astimezone(timezone.utc)

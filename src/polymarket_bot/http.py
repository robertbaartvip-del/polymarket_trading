from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping
from typing import Any

import httpx

from .exceptions import ApiError


class AsyncJsonClient:
    def __init__(
        self,
        *,
        base_url: str,
        timeout_seconds: float,
        retry_attempts: int,
        retry_backoff_seconds: float,
        default_headers: Mapping[str, str] | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.retry_attempts = retry_attempts
        self.retry_backoff_seconds = retry_backoff_seconds
        self._client = httpx.AsyncClient(
            base_url=self.base_url,
            timeout=httpx.Timeout(timeout_seconds),
            headers={"Accept": "application/json", **(default_headers or {})},
        )

    async def close(self) -> None:
        await self._client.aclose()

    async def get(self, path: str, *, params: Mapping[str, Any] | None = None) -> Any:
        return await self._request("GET", path, params=params)

    async def post(self, path: str, *, json_body: Any) -> Any:
        return await self._request("POST", path, json=json_body)

    async def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        last_error: Exception | None = None
        for attempt in range(1, self.retry_attempts + 1):
            try:
                response = await self._client.request(method, path, **kwargs)
                if response.status_code in {429, 500, 502, 503, 504}:
                    raise ApiError(
                        f"{method} {self.base_url}{path} returned retryable status {response.status_code}: {response.text}"
                    )
                response.raise_for_status()
                if not response.content:
                    return None
                return response.json()
            except (httpx.HTTPError, json.JSONDecodeError, ApiError) as exc:
                last_error = exc
                if attempt == self.retry_attempts:
                    break
                await asyncio.sleep(self.retry_backoff_seconds * attempt)
        error_detail = "unknown error"
        if last_error is not None:
            error_detail = str(last_error).strip() or repr(last_error)
        raise ApiError(f"{method} {self.base_url}{path} failed after retries: {error_detail}")

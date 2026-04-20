from __future__ import annotations

import asyncio
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from eth_account import Account

from py_clob_client.client import ClobClient
from py_clob_client.clob_types import (
    ApiCreds,
    AssetType,
    BalanceAllowanceParams,
    OpenOrderParams,
    OrderArgs,
    OrderType,
    PartialCreateOrderOptions,
)

from .config import ApiSettings, ExecutionSettings
from .exceptions import ExecutionError
from .models import ExecutionReport, MarketSnapshot, OrderIntent


class BaseExecutionEngine:
    async def place_limit_order(self, intent: OrderIntent) -> ExecutionReport:
        raise NotImplementedError

    async def cancel_order(self, order_id: str) -> dict[str, Any]:
        raise NotImplementedError

    async def cancel_all(self) -> dict[str, Any]:
        raise NotImplementedError

    async def get_open_orders(self, market_id: str | None = None) -> list[dict[str, Any]]:
        raise NotImplementedError

    async def get_order(self, order_id: str) -> dict[str, Any]:
        raise NotImplementedError

    async def heartbeat(self) -> dict[str, Any]:
        return {"ok": True}

    async def get_balance_allowance(self) -> dict[str, Any]:
        return {}

    async def get_token_balance_allowance(self, token_id: str) -> dict[str, Any]:
        return {}

    async def update_token_balance_allowance(self, token_id: str) -> dict[str, Any]:
        """Refresh CLOB-side conditional token balance/allowance view (no-op in paper)."""
        return {}

    async def get_auth_diagnostics(self) -> dict[str, Any]:
        return {"mode": "paper"}

    async def close(self) -> None:
        return None


@dataclass(slots=True)
class PaperOrder:
    order_id: str
    intent: OrderIntent
    created_at: datetime
    remaining_size: float


class PaperExecutionEngine(BaseExecutionEngine):
    def __init__(self) -> None:
        self._orders: dict[str, PaperOrder] = {}

    async def place_limit_order(self, intent: OrderIntent) -> ExecutionReport:
        order_id = f"paper-{uuid.uuid4()}"
        created_at = datetime.now(timezone.utc)
        self._orders[order_id] = PaperOrder(
            order_id=order_id,
            intent=intent,
            created_at=created_at,
            remaining_size=intent.size,
        )
        return ExecutionReport(
            order_id=order_id,
            status="live",
            token_id=intent.token_id,
            side=intent.side,
            price=intent.price,
            size=intent.size,
            post_only=intent.post_only,
            created_at=created_at,
            order_type=intent.order_type,
            remaining_size=intent.size,
            acknowledged_at=created_at,
            client_order_id=intent.client_order_id,
            raw={"mode": "paper"},
        )

    async def cancel_order(self, order_id: str) -> dict[str, Any]:
        removed = self._orders.pop(order_id, None)
        return {"success": removed is not None, "order_id": order_id}

    async def cancel_all(self) -> dict[str, Any]:
        count = len(self._orders)
        self._orders.clear()
        return {"success": True, "cancelled": count}

    async def get_open_orders(self, market_id: str | None = None) -> list[dict[str, Any]]:
        return [
            {
                "id": order.order_id,
                "token_id": order.intent.token_id,
                "price": order.intent.price,
                "size": order.intent.size,
                "remaining_size": order.remaining_size,
                "side": order.intent.side,
            }
            for order in self._orders.values()
        ]

    async def get_order(self, order_id: str) -> dict[str, Any]:
        order = self._orders.get(order_id)
        if order is None:
            return {"id": order_id, "status": "unknown"}
        return {
            "id": order.order_id,
            "status": "live",
            "token_id": order.intent.token_id,
            "price": order.intent.price,
            "size": order.intent.size,
            "remaining_size": order.remaining_size,
            "side": order.intent.side,
        }

    def process_snapshot(self, snapshot: MarketSnapshot) -> list[ExecutionReport]:
        fills: list[ExecutionReport] = []
        for order_id, paper_order in list(self._orders.items()):
            state = snapshot.up if paper_order.intent.token_id == snapshot.up.token_id else snapshot.down
            book = state.book
            fill_size = 0.0
            if paper_order.intent.side == "BUY":
                best_ask = book.best_ask
                if best_ask is not None and best_ask <= paper_order.intent.price:
                    fill_size = min(book.best_ask_size, paper_order.remaining_size)
            else:
                best_bid = book.best_bid
                if best_bid is not None and best_bid >= paper_order.intent.price:
                    fill_size = min(book.best_bid_size, paper_order.remaining_size)

            if fill_size > 0:
                paper_order.remaining_size = max(0.0, paper_order.remaining_size - fill_size)
                status = "filled" if paper_order.remaining_size <= 0 else "partial"
                fills.append(
                    ExecutionReport(
                        order_id=order_id,
                        status=status,
                        token_id=paper_order.intent.token_id,
                        side=paper_order.intent.side,
                        price=paper_order.intent.price,
                        size=paper_order.intent.size,
                        post_only=paper_order.intent.post_only,
                        created_at=paper_order.created_at,
                        order_type=paper_order.intent.order_type,
                        filled_size=fill_size,
                        remaining_size=paper_order.remaining_size,
                        liquidity_role="maker" if paper_order.intent.post_only else "taker",
                        acknowledged_at=snapshot.captured_at,
                        client_order_id=paper_order.intent.client_order_id,
                        raw={"mode": "paper", "filled_at": snapshot.captured_at.isoformat()},
                    )
                )
                if paper_order.remaining_size <= 0:
                    self._orders.pop(order_id, None)
        return fills


class LiveExecutionEngine(BaseExecutionEngine):
    def __init__(self, api_settings: ApiSettings, execution_settings: ExecutionSettings) -> None:
        self._api_settings = api_settings
        self._execution_settings = execution_settings
        self._api_creds_source = "provided"
        creds = None
        if (
            execution_settings.api_key
            and execution_settings.api_secret
            and execution_settings.api_passphrase
        ):
            creds = ApiCreds(
                api_key=execution_settings.api_key,
                api_secret=execution_settings.api_secret,
                api_passphrase=execution_settings.api_passphrase,
            )

        self._client = ClobClient(
            api_settings.clob_api_url,
            chain_id=137,
            key=execution_settings.private_key,
            creds=creds,
            signature_type=execution_settings.signature_type,
            funder=execution_settings.funder,
        )
        if creds is None:
            self._api_creds_source = "derived"
            derived_creds = self._derive_api_creds_with_retry()
            self._client.set_api_creds(derived_creds)

    def _derive_api_creds_with_retry(self) -> ApiCreds:
        attempts = max(1, int(self._api_settings.retry_attempts) + 2)
        base_backoff = max(0.25, float(self._api_settings.retry_backoff_seconds))
        last_exc: Exception | None = None

        for attempt in range(1, attempts + 1):
            try:
                return self._client.create_or_derive_api_creds()
            except Exception as exc:
                last_exc = exc
                if attempt >= attempts:
                    break
                # Startup-only retry: tolerate transient TLS/EOF handshake failures.
                delay_seconds = min(base_backoff * (2 ** (attempt - 1)), 8.0)
                time.sleep(delay_seconds)

        raise ExecutionError(
            "Failed to derive CLOB API credentials after "
            f"{attempts} attempts: {last_exc}"
        ) from last_exc

    async def place_limit_order(self, intent: OrderIntent) -> ExecutionReport:
        try:
            return await asyncio.to_thread(self._place_limit_order_sync, intent)
        except Exception as exc:
            raise ExecutionError(f"Failed to place limit order: {exc}") from exc

    def _place_limit_order_sync(self, intent: OrderIntent) -> ExecutionReport:
        expiration = int(intent.expires_at.timestamp()) if intent.expires_at is not None else 0
        client_order_id = intent.client_order_id or str(uuid.uuid4())
        started_at = time.perf_counter()
        options = PartialCreateOrderOptions()
        signed_order = self._client.create_order(
            OrderArgs(
                token_id=intent.token_id,
                price=intent.price,
                size=intent.size,
                side=intent.side,
                expiration=expiration,
            ),
            options,
        )
        response = self._client.post_order(
            signed_order,
            orderType=getattr(OrderType, intent.order_type),
        )
        acknowledged_at = datetime.now(timezone.utc)
        elapsed_ms = (time.perf_counter() - started_at) * 1000.0
        filled_size = float(response.get("filled_size") or response.get("matchedSize") or 0.0)
        remaining_size = response.get("remaining_size")
        return ExecutionReport(
            order_id=str(response.get("orderID") or response.get("id") or ""),
            status=str(response.get("status") or "unknown"),
            token_id=intent.token_id,
            side=intent.side,
            price=intent.price,
            size=intent.size,
            post_only=intent.post_only,
            created_at=acknowledged_at,
            order_type=intent.order_type,
            filled_size=filled_size,
            remaining_size=float(remaining_size) if remaining_size is not None else None,
            liquidity_role="maker" if intent.post_only else None,
            acknowledged_at=acknowledged_at,
            client_order_id=client_order_id,
            raw={**response, "ack_latency_ms": elapsed_ms},
        )

    async def cancel_order(self, order_id: str) -> dict[str, Any]:
        try:
            return await asyncio.to_thread(self._client.cancel, order_id)
        except Exception as exc:
            raise ExecutionError(f"Failed to cancel order {order_id}: {exc}") from exc

    async def cancel_all(self) -> dict[str, Any]:
        try:
            return await asyncio.to_thread(self._client.cancel_all)
        except Exception as exc:
            raise ExecutionError(f"Failed to cancel all orders: {exc}") from exc

    async def get_open_orders(self, market_id: str | None = None) -> list[dict[str, Any]]:
        params = OpenOrderParams(market=market_id) if market_id else OpenOrderParams()
        try:
            return await asyncio.to_thread(self._client.get_orders, params)
        except Exception as exc:
            raise ExecutionError(f"Failed to fetch open orders: {exc}") from exc

    async def get_order(self, order_id: str) -> dict[str, Any]:
        try:
            return await asyncio.to_thread(self._client.get_order, order_id)
        except Exception as exc:
            raise ExecutionError(f"Failed to fetch order {order_id}: {exc}") from exc

    async def heartbeat(self) -> dict[str, Any]:
        try:
            return await asyncio.to_thread(self._client.get_ok)
        except Exception as exc:
            raise ExecutionError(f"Failed heartbeat: {exc}") from exc

    async def get_balance_allowance(self) -> dict[str, Any]:
        try:
            params = BalanceAllowanceParams(asset_type=AssetType.COLLATERAL)
            return await asyncio.to_thread(self._client.get_balance_allowance, params)
        except Exception as exc:
            raise ExecutionError(f"Failed to fetch balance allowance: {exc}") from exc

    async def get_token_balance_allowance(self, token_id: str) -> dict[str, Any]:
        try:
            params = BalanceAllowanceParams(asset_type=AssetType.CONDITIONAL, token_id=token_id)
            return await asyncio.to_thread(self._client.get_balance_allowance, params)
        except Exception as exc:
            raise ExecutionError(f"Failed to fetch token balance allowance: {exc}") from exc

    async def update_token_balance_allowance(self, token_id: str) -> dict[str, Any]:
        try:
            params = BalanceAllowanceParams(asset_type=AssetType.CONDITIONAL, token_id=token_id)
            return await asyncio.to_thread(self._client.update_balance_allowance, params)
        except Exception as exc:
            raise ExecutionError(f"Failed to update token balance allowance: {exc}") from exc

    async def get_auth_diagnostics(self) -> dict[str, Any]:
        client_creds = getattr(self._client, "creds", None)
        api_key = getattr(client_creds, "api_key", None) if client_creds is not None else None
        return {
            "mode": "live",
            "signer_address": _derive_signer_address(self._execution_settings.private_key),
            "funder_address": self._execution_settings.funder,
            "signature_type": self._execution_settings.signature_type,
            "api_creds_source": self._api_creds_source,
            "has_api_creds": bool(api_key),
            "api_key_prefix": f"{api_key[:6]}..." if api_key else None,
        }


def _derive_signer_address(private_key: str | None) -> str | None:
    if not private_key:
        return None
    normalized = private_key[2:] if private_key.startswith("0x") else private_key
    return Account.from_key(normalized).address


def build_execution_engine(
    api_settings: ApiSettings,
    execution_settings: ExecutionSettings,
) -> BaseExecutionEngine:
    if execution_settings.is_live:
        return LiveExecutionEngine(api_settings, execution_settings)
    return PaperExecutionEngine()

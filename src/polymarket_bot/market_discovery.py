from __future__ import annotations

import json
import re
from typing import Any

from .config import ApiSettings, DiscoverySettings
from .exceptions import ApiError, DiscoveryError
from .http import AsyncJsonClient
from .models import DiscoveredMarket, time_window_seconds, to_utc_datetime, utc_now


class GammaMarketDiscovery:
    def __init__(self, api_settings: ApiSettings, settings: DiscoverySettings) -> None:
        self.settings = settings
        self._client = AsyncJsonClient(
            base_url=api_settings.gamma_api_url,
            timeout_seconds=api_settings.timeout_seconds,
            retry_attempts=api_settings.retry_attempts,
            retry_backoff_seconds=api_settings.retry_backoff_seconds,
        )

    async def close(self) -> None:
        await self._client.close()

    async def find_active_btc_market(self) -> DiscoveredMarket:
        if self.settings.preferred_market_slug:
            preferred_market = await self._find_market_by_slug(self.settings.preferred_market_slug)
            if preferred_market is not None:
                return preferred_market

        event_market = await self._find_active_market_from_events()
        if event_market is not None:
            return event_market

        search_market = await self._find_active_market_from_search()
        if search_market is not None:
            return search_market

        best_market: DiscoveredMarket | None = None
        best_score = float("-inf")

        for page_index in range(self.settings.max_pages):
            offset = page_index * self.settings.page_limit
            payload = await self._client.get(
                "/markets",
                params={
                    "active": "true",
                    "closed": "false",
                    "limit": str(self.settings.page_limit),
                    "offset": str(offset),
                },
            )

            if not payload:
                break

            for raw_market in payload:
                parsed = self._parse_candidate(raw_market)
                if parsed is None:
                    continue
                score = self._score_market(raw_market, parsed)
                if score > best_score:
                    best_score = score
                    best_market = parsed

        if best_market is None:
            raise DiscoveryError("Could not find an active BTC 5-minute Polymarket market")

        return best_market

    async def _find_active_market_from_events(self) -> DiscoveredMarket | None:
        best_market: DiscoveredMarket | None = None
        best_score = float("-inf")

        for page_index in range(self.settings.max_pages):
            offset = page_index * self.settings.page_limit
            params: dict[str, str] = {
                "active": "true",
                "closed": "false",
                "limit": str(self.settings.page_limit),
                "offset": str(offset),
                # Gamma API query params have changed over time; keep these optional.
                "order": "volume_24hr",
                "ascending": "false",
            }
            try:
                payload = await self._client.get("/events", params=params)
            except ApiError:
                # Fallback for stricter Gamma validation (e.g., 422 on unknown order fields).
                payload = await self._client.get(
                    "/events",
                    params={
                        "active": "true",
                        "closed": "false",
                        "limit": str(self.settings.page_limit),
                        "offset": str(offset),
                    },
                )

            if not payload:
                break

            for raw_event in payload:
                if not _is_btc_5m_event(raw_event, self.settings):
                    continue
                for raw_market in raw_event.get("markets") or []:
                    market_with_event = _merge_event_into_market(raw_market, raw_event)
                    parsed = self._parse_candidate(market_with_event)
                    if parsed is None:
                        continue
                    score = self._score_market(market_with_event, parsed)
                    if score > best_score:
                        best_score = score
                        best_market = parsed

        return best_market

    async def _find_active_market_from_search(self) -> DiscoveredMarket | None:
        search_queries = (
            "BTC 5 min",
            "Bitcoin Up or Down",
            "btc-updown-5m",
        )
        best_market: DiscoveredMarket | None = None
        best_score = float("-inf")

        for query in search_queries:
            payload = await self._client.get("/public-search", params={"q": query})
            for raw_event in _extract_search_events(payload):
                if not _is_btc_5m_event(raw_event, self.settings):
                    continue
                for raw_market in raw_event.get("markets") or []:
                    market_with_event = _merge_event_into_market(raw_market, raw_event)
                    parsed = self._parse_candidate(market_with_event)
                    if parsed is None:
                        continue
                    score = self._score_market(market_with_event, parsed)
                    if score > best_score:
                        best_score = score
                        best_market = parsed

            if best_market is not None:
                return best_market

        return None

    async def _find_market_by_slug(self, slug: str) -> DiscoveredMarket | None:
        preferred_family_slug = _extract_slug_family(slug)
        preferred_slug_timestamp = _extract_slug_timestamp(slug)

        if preferred_family_slug:
            # Support passing just the rolling family slug (e.g. "btc-updown-5m")
            # and resolve the current bucket automatically.
            rolling_market = await self._find_active_market_by_rolling_slug(preferred_family_slug)
            if rolling_market is not None:
                return rolling_market

        payload = await self._client.get("/markets", params={"slug": slug})
        if not payload:
            if preferred_family_slug:
                return await self._find_active_market_by_slug_family(preferred_family_slug)
            return None

        candidates = payload if isinstance(payload, list) else [payload]
        preferred_series_slug: str | None = None
        for raw_market in candidates:
            parsed = self._parse_candidate(raw_market)
            if parsed is not None:
                return parsed
            preferred_series_slug = preferred_series_slug or _extract_series_slug(raw_market)

        if preferred_family_slug:
            family_market = await self._find_active_market_by_slug_family(preferred_family_slug)
            if family_market is not None:
                return family_market

        if preferred_series_slug:
            return await self._find_active_market_in_series(preferred_series_slug)
        return None

    async def _find_active_market_by_slug_family(self, family_slug: str) -> DiscoveredMarket | None:
        best_market: DiscoveredMarket | None = None
        best_score = float("-inf")

        for page_index in range(self.settings.max_pages):
            offset = page_index * self.settings.page_limit
            payload = await self._client.get(
                "/markets",
                params={
                    "active": "true",
                    "closed": "false",
                    "limit": str(self.settings.page_limit),
                    "offset": str(offset),
                },
            )

            if not payload:
                break

            for raw_market in payload:
                raw_slug = str(raw_market.get("slug") or "")
                if _extract_slug_family(raw_slug) != family_slug:
                    continue
                parsed = self._parse_candidate(raw_market)
                if parsed is None:
                    continue
                score = self._score_market(raw_market, parsed)
                if score > best_score:
                    best_score = score
                    best_market = parsed

        return best_market

    async def _find_active_market_by_rolling_slug(self, family_slug: str) -> DiscoveredMarket | None:
        for candidate_slug in _candidate_rolling_slugs(family_slug):
            payload = await self._client.get("/markets", params={"slug": candidate_slug})
            if not payload:
                continue

            candidates = payload if isinstance(payload, list) else [payload]
            for raw_market in candidates:
                parsed = self._parse_candidate(raw_market)
                if parsed is not None:
                    return parsed

        return None

    async def _find_active_market_in_series(self, series_slug: str) -> DiscoveredMarket | None:
        best_market: DiscoveredMarket | None = None
        best_score = float("-inf")

        for page_index in range(self.settings.max_pages):
            offset = page_index * self.settings.page_limit
            payload = await self._client.get(
                "/markets",
                params={
                    "active": "true",
                    "closed": "false",
                    "limit": str(self.settings.page_limit),
                    "offset": str(offset),
                },
            )

            if not payload:
                break

            for raw_market in payload:
                if _extract_series_slug(raw_market) != series_slug:
                    continue
                parsed = self._parse_candidate(raw_market)
                if parsed is None:
                    continue
                score = self._score_market(raw_market, parsed)
                if score > best_score:
                    best_score = score
                    best_market = parsed

        return best_market

    def _parse_candidate(self, raw_market: dict[str, Any]) -> DiscoveredMarket | None:
        if not raw_market.get("active") or raw_market.get("closed"):
            return None
        if raw_market.get("archived"):
            return None

        question = str(raw_market.get("question") or "")
        events = raw_market.get("events") or []
        title = str(events[0].get("title") if events else "")
        description = str(raw_market.get("description") or "")
        start_time = to_utc_datetime(raw_market.get("startDate"))
        end_time = to_utc_datetime(raw_market.get("endDate"))
        if end_time is not None:
            # Rolling 5-minute BTC markets should be imminently expiring.
            # Gamma occasionally surfaces stale or far-future markets as "active";
            # exclude anything not tradable right now.
            seconds_to_expiry = (end_time - utc_now()).total_seconds()
            if seconds_to_expiry <= 0:
                return None

        if not _is_btc_5m_market(
            raw_market,
            self.settings,
            question=question,
            title=title,
            description=description,
            start_time=start_time,
            end_time=end_time,
        ):
            return None

        outcomes = _coerce_json_list(raw_market.get("outcomes"))
        token_ids = _coerce_json_list(raw_market.get("clobTokenIds"))
        if len(outcomes) != 2 or len(token_ids) != 2:
            return None

        up_token_id, down_token_id = _map_up_down_tokens(question, title, outcomes, token_ids)
        if up_token_id is None or down_token_id is None:
            return None

        return DiscoveredMarket(
            market_id=str(raw_market.get("id") or raw_market.get("conditionId") or ""),
            condition_id=str(raw_market.get("conditionId") or ""),
            question=question,
            slug=str(raw_market.get("slug") or ""),
            start_time=start_time,
            end_time=end_time,
            up_token_id=up_token_id,
            down_token_id=down_token_id,
            tick_size=float(raw_market.get("orderPriceMinTickSize") or 0.01),
            min_order_size=float(raw_market.get("orderMinSize") or 5.0),
            neg_risk=bool(raw_market.get("negRisk") or False),
            accepting_orders=bool(raw_market.get("acceptingOrders") or False),
            raw=raw_market,
        )

    def _score_market(self, raw_market: dict[str, Any], market: DiscoveredMarket) -> float:
        question = market.question.lower()
        title = " ".join(
            str(event.get("title") or "") for event in (raw_market.get("events") or [])
        ).lower()
        text = f"{question} {title}"

        score = 0.0
        if market.accepting_orders:
            score += 25
        if market.seconds_to_expiry is not None:
            # Strongly prefer "soon expiring" rolling windows; deprioritize far future markets.
            if 30 <= market.seconds_to_expiry <= 10 * 60:
                score += 30
            elif market.seconds_to_expiry <= 30 * 60:
                score += 10
            elif market.seconds_to_expiry >= 6 * 60 * 60:
                score -= 25

        duration_seconds = time_window_seconds(market.start_time, market.end_time)
        if duration_seconds is not None and 240 <= duration_seconds <= 360:
            score += 20

        if any(keyword in text for keyword in ("up", "higher", "rise", "gain", "above")):
            score += 10
        if "5 minute" in text or "5 minutes" in text or "5 min" in text:
            score += 10

        score += float(raw_market.get("liquidityClob") or raw_market.get("liquidity") or 0.0) / 1000.0
        score += float(raw_market.get("volume24hrClob") or raw_market.get("volume24hr") or 0.0) / 10000.0
        return score


def should_refresh_market(
    market: DiscoveredMarket | None,
    *,
    loop_time: float,
    last_discovery_monotonic: float,
    market_refresh_seconds: float,
    loop_interval_seconds: float,
) -> bool:
    if market is None:
        return True

    elapsed = loop_time - last_discovery_monotonic
    if elapsed >= market_refresh_seconds:
        return True

    if not market.accepting_orders:
        return True

    rollover_buffer_seconds = max(loop_interval_seconds * 2.0, 5.0)
    seconds_to_expiry = market.seconds_to_expiry
    if seconds_to_expiry is not None and seconds_to_expiry <= rollover_buffer_seconds:
        return True

    return False


def _coerce_json_list(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(item) for item in value]
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            if isinstance(parsed, list):
                return [str(item) for item in parsed]
        except json.JSONDecodeError:
            return []
    return []


def _map_up_down_tokens(
    question: str,
    title: str,
    outcomes: list[str],
    token_ids: list[str],
) -> tuple[str | None, str | None]:
    normalized_outcomes = [outcome.strip().lower() for outcome in outcomes]
    mapping = dict(zip(normalized_outcomes, token_ids, strict=False))

    if "up" in mapping and "down" in mapping:
        return mapping["up"], mapping["down"]
    if "higher" in mapping and "lower" in mapping:
        return mapping["higher"], mapping["lower"]

    text = f"{question} {title}".lower()
    positive_question = any(word in text for word in ("up", "higher", "rise", "gain", "above"))
    negative_question = any(word in text for word in ("down", "lower", "fall", "drop", "below"))

    if "yes" in mapping and "no" in mapping:
        if positive_question and not negative_question:
            return mapping["yes"], mapping["no"]
        if negative_question and not positive_question:
            return mapping["no"], mapping["yes"]

    return None, None


def _extract_series_slug(raw_market: dict[str, Any]) -> str | None:
    direct_series_slug = raw_market.get("seriesSlug")
    if direct_series_slug:
        return str(direct_series_slug)

    for event in raw_market.get("events") or []:
        event_series_slug = event.get("seriesSlug")
        if event_series_slug:
            return str(event_series_slug)
        for series in event.get("series") or []:
            slug = series.get("slug")
            if slug:
                return str(slug)
    return None


def _merge_event_into_market(raw_market: dict[str, Any], raw_event: dict[str, Any]) -> dict[str, Any]:
    merged_market = dict(raw_market)
    market_events = list(raw_market.get("events") or [])
    if market_events:
        return merged_market

    merged_event = dict(raw_event)
    merged_event.pop("markets", None)
    merged_market["events"] = [merged_event]
    return merged_market


def _extract_search_events(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, dict):
        events = payload.get("events")
        if isinstance(events, list):
            return [event for event in events if isinstance(event, dict)]
        return []
    if isinstance(payload, list):
        return [event for event in payload if isinstance(event, dict)]
    return []


def _is_btc_5m_event(raw_event: dict[str, Any], settings: DiscoverySettings) -> bool:
    if not raw_event.get("active") or raw_event.get("closed"):
        return False
    if raw_event.get("archived"):
        return False

    title = str(raw_event.get("title") or "")
    description = str(raw_event.get("description") or "")
    slug = str(raw_event.get("slug") or "")
    series_slug = str(raw_event.get("seriesSlug") or "")
    start_time = to_utc_datetime(raw_event.get("startDate") or raw_event.get("startTime"))
    end_time = to_utc_datetime(raw_event.get("endDate"))

    return _matches_btc_5m_identity(
        settings,
        question=title,
        title=title,
        description=description,
        slug=slug,
        series_slug=series_slug,
        start_time=start_time,
        end_time=end_time,
    )


def _is_btc_5m_market(
    raw_market: dict[str, Any],
    settings: DiscoverySettings,
    question: str,
    title: str,
    description: str,
    start_time,
    end_time,
) -> bool:
    slug = str(raw_market.get("slug") or "")
    series_slug = _extract_series_slug(raw_market) or ""
    return _matches_btc_5m_identity(
        settings,
        question=question,
        title=title,
        description=description,
        slug=slug,
        series_slug=series_slug,
        start_time=start_time,
        end_time=end_time,
    )


def _matches_btc_5m_identity(
    settings: DiscoverySettings,
    question: str,
    title: str,
    description: str,
    slug: str,
    series_slug: str,
    start_time,
    end_time,
) -> bool:
    haystack = " ".join([question, title, description, slug, series_slug]).lower()
    has_asset_match = any(keyword in haystack for keyword in settings.asset_keywords)
    duration_seconds = time_window_seconds(start_time, end_time)
    has_duration_match = duration_seconds is not None and 240 <= duration_seconds <= 360
    has_window_text = any(keyword in haystack for keyword in settings.window_keywords)
    has_slug_window = any(token in haystack for token in ("updown-5m", "up-or-down-5m", "5m"))

    return has_asset_match and (has_window_text or has_duration_match or has_slug_window)


def _extract_slug_family(slug: str | None) -> str | None:
    if not slug:
        return None

    normalized_slug = slug.strip().strip("/")
    if not normalized_slug:
        return None

    return re.sub(r"-\d+$", "", normalized_slug)


def _extract_slug_timestamp(slug: str | None) -> int | None:
    if not slug:
        return None

    normalized_slug = slug.strip().strip("/")
    match = re.search(r"-(\d+)$", normalized_slug)
    if match is None:
        return None
    return int(match.group(1))


def _candidate_rolling_slugs(family_slug: str, now=None) -> list[str]:
    reference_time = now or utc_now()
    bucket_seconds = 300
    current_bucket = int(reference_time.timestamp()) // bucket_seconds * bucket_seconds
    candidate_offsets = (0, 300, -300, 600, -600)

    return [f"{family_slug}-{current_bucket + offset}" for offset in candidate_offsets]
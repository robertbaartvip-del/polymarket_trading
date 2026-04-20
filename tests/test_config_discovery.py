from polymarket_bot.config import _parse_market_slug
from datetime import datetime, timezone

from polymarket_bot.market_discovery import (
    _candidate_rolling_slugs,
    _extract_series_slug,
    _extract_slug_family,
    _extract_slug_timestamp,
    _extract_search_events,
    _is_btc_5m_event,
    _is_btc_5m_market,
    _merge_event_into_market,
)
from polymarket_bot.config import DiscoverySettings


def test_parse_market_slug_from_direct_slug() -> None:
    assert _parse_market_slug("btc-updown-5m-1773847200", None) == "btc-updown-5m-1773847200"


def test_parse_market_slug_from_event_url() -> None:
    assert (
        _parse_market_slug(None, "https://polymarket.com/event/btc-updown-5m-1773847200")
        == "btc-updown-5m-1773847200"
    )


def test_extract_series_slug_from_event_series() -> None:
    raw_market = {
        "events": [
            {
                "series": [
                    {"slug": "btc-up-or-down-5m"},
                ]
            }
        ]
    }
    assert _extract_series_slug(raw_market) == "btc-up-or-down-5m"


def test_extract_series_slug_from_event_field() -> None:
    raw_market = {
        "events": [
            {
                "seriesSlug": "btc-up-or-down-5m",
            }
        ]
    }
    assert _extract_series_slug(raw_market) == "btc-up-or-down-5m"


def test_extract_slug_family_from_timestamped_market_slug() -> None:
    assert _extract_slug_family("btc-updown-5m-1773847800") == "btc-updown-5m"


def test_extract_slug_family_from_series_slug() -> None:
    assert _extract_slug_family("btc-up-or-down-5m") == "btc-up-or-down-5m"


def test_extract_slug_timestamp_from_timestamped_market_slug() -> None:
    assert _extract_slug_timestamp("btc-updown-5m-1773848100") == 1773848100


def test_extract_slug_timestamp_from_series_slug() -> None:
    assert _extract_slug_timestamp("btc-up-or-down-5m") is None


def test_candidate_rolling_slugs_cover_current_and_adjacent_windows() -> None:
    now = datetime(2026, 3, 18, 15, 36, 12, tzinfo=timezone.utc)
    assert _candidate_rolling_slugs("btc-updown-5m", now=now) == [
        "btc-updown-5m-1773848100",
        "btc-updown-5m-1773848400",
        "btc-updown-5m-1773847800",
        "btc-updown-5m-1773848700",
        "btc-updown-5m-1773847500",
    ]


def _settings() -> DiscoverySettings:
    return DiscoverySettings(
        page_limit=100,
        max_pages=3,
        asset_keywords=("bitcoin", "btc"),
        window_keywords=("5 min", "5 minute", "5 minutes"),
        preferred_market_slug=None,
    )


def test_is_btc_5m_market_accepts_duration_and_slug_without_window_text() -> None:
    raw_market = {
        "slug": "btc-updown-5m-1773848700",
        "events": [{"title": "Bitcoin Up or Down - March 18, 11:45AM-11:50AM ET", "seriesSlug": "btc-up-or-down-5m"}],
    }
    assert _is_btc_5m_market(
        raw_market,
        _settings(),
        question="Bitcoin Up or Down - March 18, 11:45AM-11:50AM ET",
        title="Bitcoin Up or Down - March 18, 11:45AM-11:50AM ET",
        description="",
        start_time=datetime(2026, 3, 18, 15, 45, tzinfo=timezone.utc),
        end_time=datetime(2026, 3, 18, 15, 50, tzinfo=timezone.utc),
    ) is True


def test_is_btc_5m_event_accepts_duration_and_series_slug_without_window_text() -> None:
    raw_event = {
        "title": "Bitcoin Up or Down - March 18, 11:45AM-11:50AM ET",
        "slug": "btc-updown-5m-1773848700",
        "seriesSlug": "btc-up-or-down-5m",
        "active": True,
        "closed": False,
        "startDate": "2026-03-18T15:45:00Z",
        "endDate": "2026-03-18T15:50:00Z",
    }
    assert _is_btc_5m_event(raw_event, _settings()) is True


def test_merge_event_into_market_adds_event_context_when_missing() -> None:
    raw_market = {"slug": "btc-updown-5m-1773848700"}
    raw_event = {"slug": "btc-updown-5m-1773848700", "title": "Bitcoin Up or Down - March 18, 11:45AM-11:50AM ET", "markets": [raw_market]}
    merged = _merge_event_into_market(raw_market, raw_event)
    assert merged["events"][0]["title"] == "Bitcoin Up or Down - March 18, 11:45AM-11:50AM ET"


def test_extract_search_events_from_dict_payload() -> None:
    payload = {"events": [{"slug": "btc-updown-5m-1773848700"}], "markets": []}
    assert _extract_search_events(payload) == [{"slug": "btc-updown-5m-1773848700"}]
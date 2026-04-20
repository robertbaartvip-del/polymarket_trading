from datetime import timezone

from polymarket_bot.clients.spot_coinbase import _parse_coinbase_time
from polymarket_bot.models import normalize_iso_datetime, to_utc_datetime
from polymarket_bot.orderbook import _parse_timestamp


def test_normalize_iso_datetime_trims_nanoseconds() -> None:
    assert (
        normalize_iso_datetime("2026-03-18T15:52:58.789827242+00:00")
        == "2026-03-18T15:52:58.789827+00:00"
    )


def test_to_utc_datetime_accepts_nanosecond_precision() -> None:
    parsed = to_utc_datetime("2026-03-18T15:52:58.789827242+00:00")
    assert parsed is not None
    assert parsed.tzinfo == timezone.utc
    assert parsed.microsecond == 789827


def test_to_utc_datetime_accepts_short_fractional_precision() -> None:
    parsed = to_utc_datetime("2026-03-17T16:58:15.41774+00:00")
    assert parsed is not None
    assert parsed.tzinfo == timezone.utc
    assert parsed.microsecond == 417740


def test_parse_timestamp_accepts_nanosecond_precision() -> None:
    parsed = _parse_timestamp("2026-03-18T15:52:58.789827242+00:00")
    assert parsed is not None
    assert parsed.tzinfo == timezone.utc
    assert parsed.microsecond == 789827


def test_parse_coinbase_time_accepts_nanosecond_precision() -> None:
    parsed = _parse_coinbase_time("2026-03-18T15:52:58.789827242Z")
    assert parsed.tzinfo == timezone.utc
    assert parsed.microsecond == 789827
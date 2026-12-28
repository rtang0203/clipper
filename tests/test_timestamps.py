"""Tests for timestamp and time-range parsing."""

from __future__ import annotations

import pytest

from clipper.timestamps import TimeRange, format_timestamp, parse_range, parse_timestamp


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("0", 0.0),
        ("42", 42.0),
        ("42.5", 42.5),
        ("0:42", 42.0),
        ("1:05", 65.0),
        ("01:05.25", 65.25),
        ("1:02:03", 3723.0),
        ("01:02:03.5", 3723.5),
    ],
)
def test_parse_timestamp_valid(raw: str, expected: float) -> None:
    assert parse_timestamp(raw) == pytest.approx(expected)


@pytest.mark.parametrize("raw", ["", "abc", "-5", "1:60", "1:60:00", "1:2:3:4"])
def test_parse_timestamp_invalid(raw: str) -> None:
    with pytest.raises(ValueError):
        parse_timestamp(raw)


def test_parse_range_formats() -> None:
    assert parse_range("0:42-0:55") == TimeRange(42.0, 55.0)
    assert parse_range("0:42+10") == TimeRange(42.0, 52.0)
    assert parse_range("1:00+0:15") == TimeRange(60.0, 75.0)
    assert parse_range("-0:15") == TimeRange(0.0, 15.0)
    assert parse_range("0:42-") == TimeRange(42.0, None)


@pytest.mark.parametrize("raw", ["", "-", "0:42", "0:55-0:42", "0:42-0:42", "0:42+0", "1-2-3", "+10"])
def test_parse_range_invalid(raw: str) -> None:
    with pytest.raises(ValueError):
        parse_range(raw)


def test_range_formatting() -> None:
    r = TimeRange(42.0, 55.5)
    assert r.duration == pytest.approx(13.5)
    assert r.to_ytdlp_section() == "*42-55.5"
    assert r.to_filename_tag() == "00m42s-00m55s_5"

    open_end = TimeRange(3665.0, None)
    assert open_end.duration is None
    assert open_end.to_ytdlp_section() == "*3665-inf"
    assert open_end.to_filename_tag() == "01h01m05s-end"


def test_format_timestamp() -> None:
    assert format_timestamp(42.0) == "0:42"
    assert format_timestamp(65.25) == "1:05.25"
    assert format_timestamp(3723.0) == "1:02:03"

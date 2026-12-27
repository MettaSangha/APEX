"""Regression tests for pagination continuity and empty-page retry."""

from __future__ import annotations

import pytest

from apex.data.adapter import DataValidationError, PublicMarketDataClient

_HOUR = 3_600_000


def _bar(timestamp: int, price: float = 100.0) -> list:
    return [timestamp, price, price + 1, price - 1, price, 1.0]


class _ScriptedClient(PublicMarketDataClient):
    def __init__(self, pages: list[list[list]]):
        self._pages = pages
        self._calls = 0
        self._max_attempts = 1
        self._base_delay = 0.0
        self._max_delay = 0.0

    def _fetch_page_raw(
        self,
        symbol: str,
        timeframe: str,
        since: int | None,
        limit: int,
    ) -> list[list]:
        page = self._pages[min(self._calls, len(self._pages) - 1)]
        self._calls += 1
        return page


def test_empty_page_is_retried_and_continuation_continues():
    start = 1_704_067_200_000
    client = _ScriptedClient(
            [
                [_bar(start), _bar(start + _HOUR)],
                [],
                [_bar(start + 2 * _HOUR)],
                [_bar(start + 3 * _HOUR)],
                [],
            ]
        )

    frame = client.fetch_range("BTC/USD", "1h", start, start + 4 * _HOUR)

    assert frame["timestamp"].tolist() == [
        start,
        start + _HOUR,
        start + 2 * _HOUR,
        start + 3 * _HOUR,
    ]


def test_page_jump_is_rejected_as_a_gap():
    start = 1_704_067_200_000
    client = _ScriptedClient(
        [
            [_bar(start), _bar(start + _HOUR)],
            [_bar(start + 3 * _HOUR)],
        ]
    )

    with pytest.raises(DataValidationError, match="gap"):
        client.fetch_range("BTC/USD", "1h", start, start + 4 * _HOUR)


def test_three_empty_pages_raise_instead_of_truncating():
    start = 1_704_067_200_000
    client = _ScriptedClient([[], [], [], [_bar(start)]])

    with pytest.raises(DataValidationError, match="stalled"):
        client.fetch_range("BTC/USD", "1h", start, start + 24 * _HOUR)
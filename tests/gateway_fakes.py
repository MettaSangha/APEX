"""Test fake exchange for the process-isolated gateway.

The fake runs in the child process. The parent only sees JSON-RPC responses.
"""

from __future__ import annotations

import copy
import json
import os
import threading
import time
from typing import Any

import ccxt


class FakeExchange:
    def __init__(self, scenario: dict[str, Any]) -> None:
        self.scenario = scenario
        self.id = "binanceus"
        self.options = {"defaultType": "spot"}
        self.urls = {"public": "https://api.binance.us/api/v3"}
        self._apex_secret_marker = scenario.get("marker", "fake-gateway-marker")
        self._calls: dict[str, int] = {}
        self._page_index = 0
        self._exchange_requests = 0
        self._exit_after = scenario.get("exit_after")
        self._exit_after_response = False
        self._calls_path = scenario.get("calls_path")
        self._pid_path = scenario.get("pid_path")
        self._env_path = scenario.get("env_path")
        self._delay_ms = float(scenario.get("delay_ms", 0))
        self._lock = threading.Lock()
        if self._pid_path:
            with open(self._pid_path, "a", encoding="utf-8") as handle:
                handle.write(f"{os.getpid()}\n")
        if self._env_path:
            with open(self._env_path, "w", encoding="utf-8") as handle:
                json.dump(dict(os.environ), handle)

    def _record(self, method: str) -> None:
        with self._lock:
            self._calls[method] = self._calls.get(method, 0) + 1
            path = self._calls_path
            if path:
                try:
                    with open(path, "a", encoding="utf-8") as handle:
                        handle.write(f"{method} {self._calls[method]}\n")
                except OSError:
                    pass

    def _maybe_error(self, method: str) -> None:
        errors = self.scenario.get("errors", {}).get(method)
        if not errors:
            return
        if isinstance(errors, int):
            if self._calls.get(method, 0) < errors:
                raise ccxt.NetworkError("transient test failure")
            return
        if isinstance(errors, list) and errors:
            mode = errors.pop(0)
            if mode == "network_error":
                raise ccxt.NetworkError("transient test failure")
            if mode == "timeout":
                raise ccxt.RequestTimeout("test timeout")
            raise RuntimeError("test failure")
        raise RuntimeError("test failure")

    def _rows(self, method: str, since: int | None, limit: int) -> list[list[Any]]:
        rows = copy.deepcopy(self.scenario.get(method, {}).get("rows", []))
        if since is not None:
            filtered: list[list[Any]] = []
            for row in rows:
                timestamp = row[0]
                # Preserve malformed rows: filtering them here would hide the
                # data defect behind a transport error. The parent validator
                # must reject them with a typed error.
                if isinstance(timestamp, bool) or not isinstance(timestamp, (int, float)):
                    filtered.append(row)
                elif timestamp >= since:
                    filtered.append(row)
            rows = filtered
        def _sort_key(row: list[Any]) -> tuple[int, float]:
            timestamp = row[0]
            if isinstance(timestamp, bool) or not isinstance(timestamp, (int, float)):
                return (1, 0.0)
            return (0, float(timestamp))

        rows.sort(key=_sort_key)
        return rows[:limit]

    def _maybe_exit(self) -> None:
        self._exchange_requests += 1
        if self._exit_after is not None and self._exchange_requests >= self._exit_after:
            self._exit_after_response = True

    def fetch_ohlcv(self, symbol, timeframe, since=None, limit=1000):
        self._record("fetch_ohlcv")
        self._maybe_error("fetch_ohlcv")
        if self._delay_ms:
            time.sleep(self._delay_ms / 1000.0)
        pages = self.scenario.get("pages")
        if pages is not None:
            page = pages[min(self._page_index, len(pages) - 1)]
            self._page_index += 1
            return copy.deepcopy(page)
        self._maybe_exit()
        return self._rows("ohlcv", since, limit)

    def fetch_trades(self, symbol, since=None, limit=1000):
        self._record("fetch_trades")
        self._maybe_error("fetch_trades")
        rows = copy.deepcopy(self.scenario.get("trades", {}).get("rows", []))
        if since is not None:
            rows = [row for row in rows if row[0] >= since]
        return rows[:limit]

    def fetch_order_book(self, symbol, limit=100):
        self._record("fetch_order_book")
        self._maybe_error("fetch_order_book")
        book = copy.deepcopy(self.scenario.get("order_book", {}))
        bids = book.get("bids", [])[:limit]
        asks = book.get("asks", [])[:limit]
        return {"bids": bids, "asks": asks}

    def fetch_ticker(self, symbol):
        self._record("fetch_ticker")
        self._maybe_error("fetch_ticker")
        return copy.deepcopy(self.scenario.get("ticker", {}))

    def fetch_markets(self):
        self._record("fetch_markets")
        self._maybe_error("fetch_markets")
        return copy.deepcopy(self.scenario.get("markets", {}))

    def fetch_timeserviceparams(self):
        self._record("fetch_timeserviceparams")
        self._maybe_error("fetch_timeserviceparams")
        return copy.deepcopy(self.scenario.get("timeservice", {}))

    def load_markets(self):
        self._record("load_markets")
        self._maybe_error("load_markets")
        return copy.deepcopy(self.scenario.get("markets", {}))

    def create_order(self, *args, **kwargs):
        raise AssertionError("private method must not be reachable through the gateway")
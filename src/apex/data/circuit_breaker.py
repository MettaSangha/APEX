"""Process-wide circuit breaker and spawn-rate limiter for gateway children.

The breaker is keyed by the gateway command plus its circuit configuration, so
independent test scenarios or clients do not share failure state. The spawn
rate is keyed by the gateway command alone and caps process creation per
time window. Both are deliberately small, dependency-free, and process-local.
"""

from __future__ import annotations

import threading
import time
from typing import Callable


class CircuitOpenError(RuntimeError):
    """The circuit is open; spawning a new child is temporarily refused."""

    def __init__(self, message: str, retry_after: float) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class SpawnRateLimitedError(RuntimeError):
    """The spawn-rate limit for this gateway command has been reached."""

    def __init__(self, message: str, retry_after: float) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class CircuitBreaker:
    def __init__(
        self,
        *,
        failure_threshold: int,
        cooldown: float,
        max_cooldown: float,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if failure_threshold < 1:
            raise ValueError("failure_threshold must be >= 1")
        if cooldown <= 0:
            raise ValueError("cooldown must be > 0")
        if max_cooldown < cooldown:
            raise ValueError("max_cooldown must be >= cooldown")
        self._failure_threshold = failure_threshold
        self._base_cooldown = cooldown
        self._max_cooldown = max_cooldown
        self._clock = clock
        self._failures = 0
        self._opened_at: float | None = None
        self._cooldown = 0.0
        self._probe_in_flight = False

    def allow(self) -> bool:
        """Return True when a probe/spawn may proceed, and consume the probe."""
        now = self._clock()
        if self._opened_at is None:
            return True
        if now - self._opened_at < self._cooldown:
            return False
        if self._probe_in_flight:
            return False
        self._probe_in_flight = True
        return True

    def record_success(self) -> None:
        self._failures = 0
        self._opened_at = None
        self._cooldown = 0.0
        self._probe_in_flight = False

    def record_failure(self) -> None:
        now = self._clock()
        if self._opened_at is None:
            self._failures += 1
            if self._failures >= self._failure_threshold:
                self._opened_at = now
                self._cooldown = self._base_cooldown
            return
        # A failure while open (including a failed half-open probe) doubles the
        # cooldown, bounded by max_cooldown.
        self._cooldown = min(self._max_cooldown, self._cooldown * 2.0)
        self._opened_at = now
        self._probe_in_flight = False
        self._failures = self._failure_threshold

    @property
    def is_open(self) -> bool:
        return self._opened_at is not None

    @property
    def retry_after(self) -> float:
        if self._opened_at is None:
            return 0.0
        return max(0.0, self._cooldown - (self._clock() - self._opened_at))


_BREAKERS: dict[str, CircuitBreaker] = {}
_BREAKERS_LOCK = threading.Lock()


def get_breaker(
    key: str,
    *,
    failure_threshold: int,
    cooldown: float,
    max_cooldown: float,
    clock: Callable[[], float] = time.monotonic,
) -> CircuitBreaker:
    with _BREAKERS_LOCK:
        breaker = _BREAKERS.get(key)
        if breaker is None:
            breaker = CircuitBreaker(
                failure_threshold=failure_threshold,
                cooldown=cooldown,
                max_cooldown=max_cooldown,
                clock=clock,
            )
            _BREAKERS[key] = breaker
        return breaker


_SPAWN_TIMES: dict[str, list[float]] = {}
_SPAWN_LOCK = threading.Lock()


def register_spawn(
    key: str,
    *,
    limit: int,
    window: float,
    clock: Callable[[], float] = time.monotonic,
) -> None:
    """Record a spawn attempt, raising before the spawn if the limit is hit."""
    if limit < 1:
        raise ValueError("limit must be >= 1")
    if window <= 0:
        raise ValueError("window must be > 0")
    now = clock()
    with _SPAWN_LOCK:
        times = [stamp for stamp in _SPAWN_TIMES.get(key, []) if now - stamp <= window]
        if len(times) >= limit:
            retry_after = max(0.0, window - (now - times[0])) if times else window
            _SPAWN_TIMES[key] = times
            raise SpawnRateLimitedError(
                f"gateway spawn rate limit exceeded ({limit} spawns per {window:g}s)",
                retry_after,
            )
        times.append(now)
        _SPAWN_TIMES[key] = times


def reset_spawn_rate(key: str) -> None:
    """Test helper: clear spawn history for a key."""
    with _SPAWN_LOCK:
        _SPAWN_TIMES.pop(key, None)
from __future__ import annotations

import time
from typing import Callable, Optional

from playwright.sync_api import Locator

from src.core.constants import DEFAULT_POLL_FREQUENCY_MS
from src.core.exceptions import WaitTimeoutError

Predicate = Callable[[], bool]


def poll_until(
    predicate: Predicate,
    timeout_seconds: float,
    description: str,
    poll_ms: Optional[int] = None,
) -> None:
    """Poll ``predicate`` until it returns truthy, or raise on timeout.

    Used for the conditions Playwright's native ``expect()`` assertions don't
    cover directly: count comparisons (``to_have_count`` is exact-match only)
    and jQuery-aware AJAX idleness. The sleep between polls is isolated here
    as the one bounded, configurable fallback wait in the framework — it is
    polling, not a fixed delay masking a race.
    """
    interval = (poll_ms if poll_ms is not None else DEFAULT_POLL_FREQUENCY_MS) / 1000.0
    deadline = time.monotonic() + timeout_seconds
    while True:
        if predicate():
            return
        if time.monotonic() >= deadline:
            raise WaitTimeoutError(condition=description, timeout=timeout_seconds)
        time.sleep(interval)


def element_count_greater_than(locator: Locator, count: int) -> Predicate:
    """Predicate: number of elements matching ``locator`` exceeds ``count``."""
    def _predicate() -> bool:
        return locator.count() > count
    return _predicate


def options_count_greater_than(locator: Locator, count: int) -> Predicate:
    """Predicate: a ``<select>`` locator has more than ``count`` ``<option>`` children."""
    def _predicate() -> bool:
        return locator.locator("option").count() > count
    return _predicate

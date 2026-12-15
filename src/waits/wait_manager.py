from __future__ import annotations

import re
import time
from typing import Callable, Optional

from playwright.sync_api import Locator, Page, TimeoutError as PlaywrightTimeoutError, expect

from src.core.constants import DEFAULT_EXPLICIT_WAIT_TIMEOUT, DEFAULT_POLL_FREQUENCY_MS
from src.core.enums import WaitConditionType
from src.core.exceptions import WaitTimeoutError
from src.core.logger import get_logger
from src.models.workflow_models import WaitConditionDefinition
from src.locators.locator_resolver import LocatorResolver
from src.waits import expected_states as es
from src.waits.ajax_monitor import AjaxMonitor

logger = get_logger("wait_manager")


class WaitManager:
    """Single entry point for all explicit waits.

    Wraps Playwright's ``expect()`` web-first assertions and ``Locator``
    waits, logs what it is waiting for, and raises :class:`WaitTimeoutError`
    with context on timeout instead of a raw Playwright/assertion error.
    """

    def __init__(
        self,
        driver: Page,
        default_timeout: int = DEFAULT_EXPLICIT_WAIT_TIMEOUT,
        default_poll_ms: int = DEFAULT_POLL_FREQUENCY_MS,
    ) -> None:
        self._driver = driver
        self._default_timeout = default_timeout
        self._default_poll_ms = default_poll_ms
        self._ajax = AjaxMonitor(driver)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def wait_for(
        self,
        action: Callable[[], None],
        description: str,
        timeout: Optional[int] = None,
    ) -> None:
        """Run ``action`` (an ``expect(...)`` call, ``Locator`` wait, or bounded
        poll), logging and translating timeouts.

        Args:
            action: Zero-argument callable performing the actual wait/assertion.
            description: Human-readable description logged during the wait.
            timeout: Override default timeout (seconds) — for logging only;
                     ``action`` must already carry the resolved timeout in ms.

        Raises:
            WaitTimeoutError: On timeout.
        """
        t = self._resolve_timeout(timeout)
        logger.debug("Waiting (up to %ds): %s", t, description)
        try:
            action()
            logger.debug("Wait satisfied: %s", description)
        except (PlaywrightTimeoutError, AssertionError) as exc:
            raise WaitTimeoutError(condition=description, timeout=t) from exc

    def wait_for_condition(
        self,
        condition_def: WaitConditionDefinition,
        element_name: str = "",
    ) -> None:
        """Resolve and execute a :class:`WaitConditionDefinition`.

        This is the primary method called by the workflow engine for
        ``pre_wait`` and ``post_wait`` definitions.
        """
        ctype = condition_def.condition
        t = condition_def.timeout
        p = condition_def.poll_frequency_ms

        # WAIT_SECONDS is a pure fixed-delay pause — bypass all readiness
        # pre-checks (document ready, AJAX idle, spinner/overlay gone) because
        # they are not meaningful for an unconditional sleep and could raise
        # WaitTimeoutError before the sleep executes (e.g. when pausing before
        # page navigation where the document is not yet loaded).
        if ctype == WaitConditionType.WAIT_SECONDS:
            self._sleep_seconds(t)
            return

        # Optional document/AJAX readiness checks first
        if condition_def.require_document_ready:
            self.wait_document_ready(timeout=t)
        if condition_def.require_ajax_idle:
            self.wait_ajax_idle(timeout=t, poll_ms=p)

        # Spinner / overlay gone first (unblock the target element)
        if condition_def.spinner_locator:
            self._wait_gone(condition_def.spinner_locator, "spinner", t)
        if condition_def.overlay_locator:
            self._wait_gone(condition_def.overlay_locator, "overlay", t)

        # Main wait condition
        locator: Optional[Locator] = None
        if condition_def.locator:
            locator = LocatorResolver.resolve(condition_def.locator, self._driver, element_name)

        desc = f"{ctype.value}" + (f" [{element_name}]" if element_name else "")
        self._dispatch(ctype, locator, condition_def, desc, t, p)

    # ------------------------------------------------------------------
    # Primitive waits — operate directly on an already-resolved Locator
    # ------------------------------------------------------------------

    def wait_visible(self, locator: Locator, timeout: Optional[int] = None) -> Locator:
        ms = self._timeout_ms(timeout)
        self.wait_for(lambda: expect(locator).to_be_visible(timeout=ms), f"visible: {locator}", timeout=timeout)
        return locator

    def wait_clickable(self, locator: Locator, timeout: Optional[int] = None) -> Locator:
        ms = self._timeout_ms(timeout)

        def _check() -> None:
            expect(locator).to_be_visible(timeout=ms)
            expect(locator).to_be_enabled(timeout=ms)

        self.wait_for(_check, f"clickable: {locator}", timeout=timeout)
        return locator

    def wait_present(self, locator: Locator, timeout: Optional[int] = None) -> Locator:
        ms = self._timeout_ms(timeout)
        self.wait_for(lambda: locator.wait_for(state="attached", timeout=ms), f"present: {locator}", timeout=timeout)
        return locator

    def wait_hidden(self, locator: Locator, timeout: Optional[int] = None) -> None:
        ms = self._timeout_ms(timeout)
        self.wait_for(lambda: expect(locator).to_be_hidden(timeout=ms), f"hidden: {locator}", timeout=timeout)

    def wait_enabled(self, locator: Locator, timeout: Optional[int] = None) -> None:
        ms = self._timeout_ms(timeout)
        self.wait_for(lambda: expect(locator).to_be_enabled(timeout=ms), "enabled", timeout=timeout)

    def wait_selected(self, locator: Locator, timeout: Optional[int] = None) -> None:
        ms = self._timeout_ms(timeout)
        self.wait_for(lambda: expect(locator).to_be_checked(timeout=ms), "selected", timeout=timeout)

    def wait_text_equals(self, locator: Locator, text: str, timeout: Optional[int] = None) -> None:
        ms = self._timeout_ms(timeout)
        self.wait_for(lambda: expect(locator).to_have_text(text, timeout=ms), f"text == '{text}'", timeout=timeout)

    def wait_text_contains(self, locator: Locator, text: str, timeout: Optional[int] = None) -> None:
        ms = self._timeout_ms(timeout)
        self.wait_for(lambda: expect(locator).to_contain_text(text, timeout=ms), f"text contains '{text}'", timeout=timeout)

    def wait_value_equals(self, locator: Locator, value: str, timeout: Optional[int] = None) -> None:
        ms = self._timeout_ms(timeout)
        self.wait_for(lambda: expect(locator).to_have_value(value, timeout=ms), f"value == '{value}'", timeout=timeout)

    def wait_attribute_equals(self, locator: Locator, name: str, value: str, timeout: Optional[int] = None) -> None:
        ms = self._timeout_ms(timeout)
        self.wait_for(
            lambda: expect(locator).to_have_attribute(name, value, timeout=ms),
            f"attribute '{name}' == '{value}'", timeout=timeout,
        )

    def wait_attribute_contains(self, locator: Locator, name: str, value: str, timeout: Optional[int] = None) -> None:
        ms = self._timeout_ms(timeout)
        pattern = re.compile(re.escape(value))
        self.wait_for(
            lambda: expect(locator).to_have_attribute(name, pattern, timeout=ms),
            f"attribute '{name}' contains '{value}'", timeout=timeout,
        )

    def wait_url_contains(self, fragment: str, timeout: Optional[int] = None) -> None:
        ms = self._timeout_ms(timeout)
        self.wait_for(
            lambda: self._driver.wait_for_url(f"**{fragment}**", timeout=ms),
            f"url contains '{fragment}'", timeout=timeout,
        )

    def _pump_sleep(self, seconds: float) -> None:
        """Pace a poll loop via a real Playwright call, not a bare ``time.sleep()``.

        Only calls that round-trip through Playwright's sync-API connection
        pump its queued protocol events; state that updates purely via
        background push (e.g. ``context.pages``) can otherwise appear stale
        for the full sleep duration. Verified against a real browser — see
        ``expected_states.poll_until`` docstring for the measured symptom.
        """
        self._driver.wait_for_timeout(seconds * 1000)

    def wait_count_greater_than(
        self, locator: Locator, count: int, timeout: Optional[int] = None, poll_ms: Optional[int] = None
    ) -> None:
        t = self._resolve_timeout(timeout)
        desc = f"count > {count}"
        predicate = es.element_count_greater_than(locator, count)
        self.wait_for(
            lambda: es.poll_until(predicate, t, desc, poll_ms=poll_ms or self._default_poll_ms, sleep=self._pump_sleep),
            desc, timeout=timeout,
        )

    def wait_options_count_greater_than(
        self, locator: Locator, count: int, timeout: Optional[int] = None, poll_ms: Optional[int] = None
    ) -> None:
        t = self._resolve_timeout(timeout)
        desc = f"options count > {count}"
        predicate = es.options_count_greater_than(locator, count)
        self.wait_for(
            lambda: es.poll_until(predicate, t, desc, poll_ms=poll_ms or self._default_poll_ms, sleep=self._pump_sleep),
            desc, timeout=timeout,
        )

    def wait_document_ready(self, timeout: Optional[int] = None) -> None:
        ms = self._timeout_ms(timeout)
        self.wait_for(
            lambda: self._driver.wait_for_load_state("load", timeout=ms),
            "document.readyState == complete", timeout=timeout,
        )

    def wait_ajax_idle(self, timeout: Optional[int] = None, poll_ms: Optional[int] = None) -> None:
        t = self._resolve_timeout(timeout)
        desc = "AJAX idle"
        self.wait_for(
            lambda: es.poll_until(
                self._ajax.is_ajax_idle, t, desc, poll_ms=poll_ms or self._default_poll_ms, sleep=self._pump_sleep
            ),
            desc, timeout=timeout,
        )

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _resolve_timeout(self, timeout: Optional[int]) -> int:
        return timeout if timeout is not None else self._default_timeout

    def _timeout_ms(self, timeout: Optional[int]) -> float:
        return self._resolve_timeout(timeout) * 1000

    def _wait_gone(self, locator_def, label: str, timeout: int) -> None:
        try:
            loc = LocatorResolver.resolve(locator_def, self._driver)
            self.wait_hidden(loc, timeout=timeout)
        except WaitTimeoutError:
            logger.debug("%s did not disappear within timeout — continuing", label)

    def _sleep_seconds(self, seconds: float) -> None:
        # Intentional fixed-duration pause — this IS the feature, not a timing workaround.
        # Per CLAUDE.md Synchronization layer: sleep must be isolated in one helper,
        # configurable, logged at WARNING, and commented with the reason.
        logger.warning(
            "Sleeping for %ss (wait_seconds — intentional fixed-delay pause)", seconds
        )
        time.sleep(seconds)

    def _dispatch(
        self,
        ctype: WaitConditionType,
        loc: Optional[Locator],
        cdef: WaitConditionDefinition,
        desc: str,
        timeout: int,
        poll_ms: int,
    ) -> None:
        if ctype == WaitConditionType.VISIBLE:
            if loc:
                self.wait_visible(loc, timeout=timeout)
        elif ctype == WaitConditionType.CLICKABLE:
            if loc:
                self.wait_clickable(loc, timeout=timeout)
        elif ctype == WaitConditionType.PRESENT:
            if loc:
                self.wait_present(loc, timeout=timeout)
        elif ctype == WaitConditionType.INVISIBLE:
            if loc:
                self.wait_hidden(loc, timeout=timeout)
        elif ctype == WaitConditionType.SELECTED:
            if loc:
                self.wait_selected(loc, timeout=timeout)
        elif ctype == WaitConditionType.URL_CONTAINS:
            if cdef.text_expected:
                self.wait_url_contains(cdef.text_expected, timeout=timeout)
        elif ctype == WaitConditionType.TEXT_EQUALS:
            if loc and cdef.text_expected is not None:
                self.wait_text_equals(loc, cdef.text_expected, timeout=timeout)
        elif ctype == WaitConditionType.TEXT_CONTAINS:
            if loc and cdef.text_expected is not None:
                self.wait_text_contains(loc, cdef.text_expected, timeout=timeout)
        elif ctype == WaitConditionType.VALUE_EQUALS:
            if loc and cdef.text_expected is not None:
                self.wait_value_equals(loc, cdef.text_expected, timeout=timeout)
        elif ctype == WaitConditionType.ATTRIBUTE_EQUALS:
            if loc and cdef.attribute_name and cdef.attribute_value is not None:
                self.wait_attribute_equals(loc, cdef.attribute_name, cdef.attribute_value, timeout=timeout)
        elif ctype == WaitConditionType.ATTRIBUTE_CONTAINS:
            if loc and cdef.attribute_name and cdef.attribute_value is not None:
                self.wait_attribute_contains(loc, cdef.attribute_name, cdef.attribute_value, timeout=timeout)
        elif ctype == WaitConditionType.COUNT_GREATER_THAN:
            if loc and cdef.minimum_count is not None:
                self.wait_count_greater_than(loc, cdef.minimum_count, timeout=timeout, poll_ms=poll_ms)
        elif ctype == WaitConditionType.OPTIONS_COUNT_GREATER_THAN:
            if loc and cdef.minimum_count is not None:
                self.wait_options_count_greater_than(loc, cdef.minimum_count, timeout=timeout, poll_ms=poll_ms)
        elif ctype == WaitConditionType.DOCUMENT_READY:
            self.wait_document_ready(timeout=timeout)
        elif ctype == WaitConditionType.AJAX_IDLE:
            self.wait_ajax_idle(timeout=timeout, poll_ms=poll_ms)
        elif ctype == WaitConditionType.SPINNER_GONE:
            if loc:
                self.wait_hidden(loc, timeout=timeout)
        elif ctype == WaitConditionType.OVERLAY_GONE:
            if loc:
                self.wait_hidden(loc, timeout=timeout)
        elif ctype == WaitConditionType.ENABLED:
            if loc:
                self.wait_enabled(loc, timeout=timeout)
        elif ctype == WaitConditionType.WAIT_SECONDS:
            # timeout is reused as sleep duration per phase 5 D-01
            self._sleep_seconds(timeout)
        else:
            logger.warning("Unhandled wait condition type: %s", ctype)

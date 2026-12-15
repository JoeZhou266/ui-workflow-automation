from __future__ import annotations

from typing import Any, List, Optional

from playwright.sync_api import Locator, Page

from src.core.exceptions import ElementActionError
from src.core.logger import get_logger
from src.models.workflow_models import LocatorDefinition, LoadCriteria
from src.locators.locator_resolver import LocatorResolver
from src.utils.screenshots import ScreenshotManager
from src.waits import expected_states as es
from src.waits.page_readiness import PageReadinessChecker
from src.waits.wait_manager import WaitManager

logger = get_logger("base_page")


def _css_escape_attr(value: str) -> str:
    """Escape double-quotes in a CSS attribute value to prevent selector injection."""
    return value.replace('"', '\\"')


def _resolve_checkbox_like_target(
    locator: LocatorDefinition, input_type: str, value: str
) -> LocatorDefinition:
    """Build a name+value CSS-selector locator for checkboxes/radios, if applicable.

    When ``value`` is set and ``locator.by == "name"``, builds
    ``input[type="<input_type>"][name="..."][value="..."]``. Otherwise
    returns ``locator`` unchanged. A module-level function (not a method) so
    it still runs as real code when called through a ``MagicMock(spec=BasePage)``
    in tests that exercise ``check``/``uncheck``/``select_radio`` directly.
    """
    if value and locator.by == "name":
        css = (
            f'input[type="{input_type}"]'
            f'[name="{_css_escape_attr(locator.value)}"]'
            f'[value="{_css_escape_attr(value)}"]'
        )
        return LocatorDefinition(by="css_selector", value=css)
    return locator


class BasePage:
    """Provides all core Playwright interaction primitives.

    All element interaction logic is centralised here. Subclasses and the
    action engine delegate to these methods rather than calling the Page
    directly. Every method resolves a fresh :class:`Locator` from
    ``self._scope`` each time — Playwright re-queries the DOM on every
    action, so there is no stale-element handling to do.
    """

    def __init__(
        self,
        driver: Page,
        wait_manager: WaitManager,
        screenshot_manager: Optional[ScreenshotManager] = None,
    ) -> None:
        self._driver = driver
        self._wm = wait_manager
        self._screenshots = screenshot_manager or ScreenshotManager()
        self._readiness = PageReadinessChecker(driver, wait_manager)

    @property
    def _scope(self):
        """The ``Page``/``ActivePage`` (or root ``Locator``, in
        :class:`BaseComponent`) that locators are resolved relative to."""
        return self._driver

    # ------------------------------------------------------------------
    # Finding elements
    # ------------------------------------------------------------------

    def find(self, locator: LocatorDefinition, name: str = "") -> Locator:
        """Resolve a locator and wait for it to be attached to the DOM."""
        loc = LocatorResolver.resolve(locator, self._scope, name)
        return self._wm.wait_present(loc)

    def find_all(self, locator: LocatorDefinition) -> List[Locator]:
        """Resolve all elements currently matching ``locator``, without waiting."""
        loc = LocatorResolver.resolve(locator, self._scope)
        return loc.all()

    # ------------------------------------------------------------------
    # Visibility / state
    # ------------------------------------------------------------------

    def is_visible(self, locator: LocatorDefinition) -> bool:
        """Return ``True`` if the element is present and visible, without waiting."""
        try:
            loc = LocatorResolver.resolve(locator, self._scope)
            return loc.is_visible()
        except Exception:
            return False

    def get_text(self, locator: LocatorDefinition, name: str = "") -> str:
        """Return stripped text content of an element."""
        loc = self.find(locator, name)
        return loc.inner_text().strip()

    def get_attribute(self, locator: LocatorDefinition, attr: str, name: str = "") -> Optional[str]:
        loc = self.find(locator, name)
        return loc.get_attribute(attr)

    # ------------------------------------------------------------------
    # Waits (delegating to WaitManager)
    # ------------------------------------------------------------------

    def wait_for_visible(
        self, locator: LocatorDefinition, timeout: Optional[int] = None
    ) -> Locator:
        loc = LocatorResolver.resolve(locator, self._scope)
        return self._wm.wait_visible(loc, timeout=timeout)

    def wait_for_clickable(
        self, locator: LocatorDefinition, timeout: Optional[int] = None
    ) -> Locator:
        loc = LocatorResolver.resolve(locator, self._scope)
        return self._wm.wait_clickable(loc, timeout=timeout)

    def wait_for_present(
        self, locator: LocatorDefinition, timeout: Optional[int] = None
    ) -> Locator:
        loc = LocatorResolver.resolve(locator, self._scope)
        return self._wm.wait_present(loc, timeout=timeout)

    def wait_for_document_ready(self) -> None:
        self._wm.wait_document_ready()

    def wait_for_ajax_idle(self) -> None:
        self._wm.wait_ajax_idle()

    def wait_for_page_ready(
        self,
        load_criteria: Optional[LoadCriteria],
        page_name: str = "",
        tab_name: str = "",
    ) -> None:
        self._readiness.wait_for_page_ready(load_criteria, page_name, tab_name)

    def wait_for_spinner_gone(self, locator: LocatorDefinition) -> None:
        loc = LocatorResolver.resolve(locator, self._scope)
        try:
            self._wm.wait_hidden(loc)
        except Exception:
            pass  # best-effort

    def wait_for_overlay_gone(self, locator: LocatorDefinition) -> None:
        self.wait_for_spinner_gone(locator)  # same logic

    def wait_for_text(
        self, locator: LocatorDefinition, expected_text: str, timeout: Optional[int] = None
    ) -> None:
        loc = LocatorResolver.resolve(locator, self._scope)
        self._wm.wait_text_contains(loc, expected_text, timeout=timeout)

    def wait_for_count(
        self, locator: LocatorDefinition, minimum_count: int, timeout: Optional[int] = None
    ) -> None:
        loc = LocatorResolver.resolve(locator, self._scope)
        self._wm.wait_count_greater_than(loc, minimum_count - 1, timeout=timeout)

    def wait_for_options_count(
        self, locator: LocatorDefinition, minimum_count: int, timeout: Optional[int] = None
    ) -> None:
        loc = LocatorResolver.resolve(locator, self._scope)
        self._wm.wait_options_count_greater_than(loc, minimum_count - 1, timeout=timeout)

    def wait_for_attribute(
        self,
        locator: LocatorDefinition,
        name: str,
        value: str,
        timeout: Optional[int] = None,
    ) -> None:
        loc = LocatorResolver.resolve(locator, self._scope)
        self._wm.wait_attribute_equals(loc, name, value, timeout=timeout)

    # ------------------------------------------------------------------
    # Interactions
    # ------------------------------------------------------------------

    def click(self, locator: LocatorDefinition, name: str = "") -> None:
        """Click the element. Playwright auto-waits for actionability first."""
        loc = LocatorResolver.resolve(locator, self._scope, name)
        loc.click()

    def safe_click(self, locator: LocatorDefinition, name: str = "") -> None:
        """Scroll into view, then click.

        Playwright's ``click()`` already retries internally until the
        element is visible, stable, enabled, and actually receiving the
        click (i.e. not obscured by an overlay) — no manual
        intercepted-click retry/sleep is needed.
        """
        loc = LocatorResolver.resolve(locator, self._scope, name)
        loc.scroll_into_view_if_needed()
        loc.click()

    def type_text(self, locator: LocatorDefinition, text: str, name: str = "") -> None:
        """Find the element and type text key-by-key, without clearing first."""
        loc = LocatorResolver.resolve(locator, self._scope, name)
        loc.press_sequentially(text)

    def clear_and_type(
        self,
        locator: LocatorDefinition,
        text: str,
        name: str = "",
        trigger_change_event: bool = False,
    ) -> None:
        """Fill the element with ``text``, optionally trigger a change event.

        Args:
            locator: Element locator.
            text: Text to type.
            name: Element name for logging.
            trigger_change_event: If ``True``, presses Tab after filling to
                                  trigger ``change`` events in AJAX-heavy apps.
        """
        loc = LocatorResolver.resolve(locator, self._scope, name)
        # fill() already clears the field and dispatches input/change events
        loc.fill(text)
        if trigger_change_event:
            loc.press("Tab")

    def select_dropdown(
        self,
        locator: LocatorDefinition,
        by: str,
        value: str,
        name: str = "",
    ) -> None:
        """Select a ``<select>`` option.

        Args:
            locator: Select element locator.
            by: One of ``'text'``, ``'value'``, or ``'index'``.
            value: The option text, value, or index string. For ``by="index"``,
                   the sentinel ``"first_valid"`` selects the first option in
                   DOM order whose ``value`` attribute is non-empty.
            name: Element name for logging.
        """
        loc = LocatorResolver.resolve(locator, self._scope, name)
        if by == "text":
            loc.select_option(label=value)
        elif by == "value":
            loc.select_option(value=value)
        elif by == "index":
            if value.strip().lower() == "first_valid":
                self._select_first_valid_option(loc, name)
            else:
                loc.select_option(index=int(value))
        else:
            raise ElementActionError(f"Unknown select_by '{by}'", element_name=name)

    def _select_first_valid_option(self, select_locator: Locator, name: str) -> None:
        """Select the first ``<option>`` whose ``value`` attribute is non-empty.

        "Non-empty" means the value attribute exists and is not blank/
        whitespace-only. Options are scanned in DOM order. Disabled state and
        visible text are not considered.

        Args:
            select_locator: Locator for the ``<select>`` element.
            name: Element name for error reporting.

        Raises:
            ElementActionError: If no option has a non-empty value attribute.
        """
        options = select_locator.locator("option")
        count = options.count()
        for i in range(count):
            raw = options.nth(i).get_attribute("value")
            if raw is not None and raw.strip():
                logger.debug(
                    "select first_valid: found option with value='%s' for '%s'",
                    raw.strip(), name,
                )
                select_locator.select_option(value=raw)
                return
        raise ElementActionError(
            "No option with a non-empty value attribute found",
            element_name=name,
        )

    def check(self, locator: LocatorDefinition, name: str = "", value: str = "") -> None:
        """Check a checkbox.

        When ``value`` is set and ``locator.by == "name"``, locates the
        checkbox via ``input[type="checkbox"][name="..."][value="..."]`` CSS
        selector. Otherwise uses ``locator`` directly. Playwright's
        ``check()`` is already idempotent — a no-op if already checked.
        """
        target = _resolve_checkbox_like_target(locator, "checkbox", value)
        loc = self.wait_for_visible(target)
        loc.check()

    def uncheck(self, locator: LocatorDefinition, name: str = "", value: str = "") -> None:
        """Uncheck a checkbox.

        Same name+value CSS-selector resolution as :meth:`check`.
        Playwright's ``uncheck()`` is idempotent — a no-op if already unchecked.
        """
        target = _resolve_checkbox_like_target(locator, "checkbox", value)
        loc = self.wait_for_visible(target)
        loc.uncheck()

    def select_radio(
        self, locator: LocatorDefinition, name: str = "", value: str = ""
    ) -> None:
        """Select a radio button.

        Same name+value CSS-selector resolution as :meth:`check`. Radio
        inputs use Playwright's ``check()`` (idempotent — a no-op if already
        selected).
        """
        target = _resolve_checkbox_like_target(locator, "radio", value)
        loc = self.wait_for_visible(target)
        loc.check()

    def open_new_window(self, type_hint: str = "window") -> None:
        """Open a new tab and switch focus to it.

        Args:
            type_hint: Accepted for JSON/API compatibility with the Selenium
                       era (``'window'`` vs ``'tab'``); Playwright has only one
                       mechanism for both — a new ``Page`` in the same
                       ``BrowserContext`` — so both hints behave identically.
        """
        new_page = self._driver.context.new_page()
        self._driver.current = new_page

    def switch_to_latest_window(self, timeout: int = 10) -> None:
        """Wait for a new page/tab to appear and switch focus to it.

        Use this after an action (e.g. clicking a link with target="_blank")
        that opens a new page asynchronously. Snapshots the context's pages
        before waiting, polls for a page not in that snapshot (set
        difference, not index — robust to unrelated pages opening/closing),
        then makes it the active page for every subsequent action.

        Args:
            timeout: Seconds to wait for the new page to appear.
        """
        old_pages = set(self._driver.context.pages)

        def _new_page_appeared() -> bool:
            return bool(set(self._driver.context.pages) - old_pages)

        # sleep must round-trip through Playwright (wait_for_timeout), not a
        # bare time.sleep() — context.pages only updates via background push
        # events, which a plain Python sleep never gives the connection a
        # chance to process. See expected_states.poll_until for the measured
        # symptom (confirmed against a real browser).
        self._wm.wait_for(
            lambda: es.poll_until(
                _new_page_appeared, timeout, "new window to appear",
                sleep=lambda s: self._driver.wait_for_timeout(s * 1000),
            ),
            "new window to appear",
            timeout=timeout,
        )
        new_pages = set(self._driver.context.pages) - old_pages
        if not new_pages:
            raise ElementActionError(
                "No new window handle found after waiting",
                element_name="switch_to_latest_window",
            )
        new_page = new_pages.pop()
        new_page.wait_for_load_state()
        self._driver.current = new_page
        new_page.bring_to_front()

    def execute_script(self, script: str) -> Any:
        """Execute an arbitrary JavaScript string in the current browser context.

        Wrapped as an IIFE so multi-statement scripts and explicit ``return``
        (the convention Selenium's ``execute_script`` supported) both work —
        Playwright's ``page.evaluate()`` treats a bare string as a single
        expression, not a function body.

        Args:
            script: JavaScript to execute.

        Returns:
            The value returned by the script (if any).
        """
        logger.debug("execute_script: %s", script[:120])
        return self._driver.evaluate(f"() => {{ {script} }}")

    def scroll_into_view(self, element: Locator) -> None:
        """Scroll the element into the viewport."""
        element.scroll_into_view_if_needed()

    def take_screenshot(self, name: str) -> Optional[str]:
        """Take a screenshot and return the saved file path."""
        return self._screenshots.capture(self._driver, name)

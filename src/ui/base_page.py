from __future__ import annotations

from typing import List, Optional

from playwright.sync_api import Locator, Page

from src.core.exceptions import ElementActionError
from src.core.logger import get_logger
from src.models.workflow_models import LocatorDefinition, LoadCriteria
from src.locators.locator_resolver import LocatorResolver
from src.utils.screenshots import ScreenshotManager
from src.waits.page_readiness import PageReadinessChecker
from src.waits.wait_manager import WaitManager

logger = get_logger("base_page")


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
        """The ``Page`` (or root ``Locator``, in :class:`BaseComponent`) that
        locators are resolved relative to."""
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
            value: The option text, value, or index string.
            name: Element name for logging.
        """
        loc = LocatorResolver.resolve(locator, self._scope, name)
        if by == "text":
            loc.select_option(label=value)
        elif by == "value":
            loc.select_option(value=value)
        elif by == "index":
            loc.select_option(index=int(value))
        else:
            raise ElementActionError(f"Unknown select_by '{by}'", element_name=name)

    def check(self, locator: LocatorDefinition, name: str = "") -> None:
        """Check a checkbox if not already checked."""
        loc = LocatorResolver.resolve(locator, self._scope, name)
        loc.check()

    def uncheck(self, locator: LocatorDefinition, name: str = "") -> None:
        """Uncheck a checkbox if currently checked."""
        loc = LocatorResolver.resolve(locator, self._scope, name)
        loc.uncheck()

    def scroll_into_view(self, element: Locator) -> None:
        """Scroll the element into the viewport."""
        element.scroll_into_view_if_needed()

    def take_screenshot(self, name: str) -> Optional[str]:
        """Take a screenshot and return the saved file path."""
        return self._screenshots.capture(self._driver, name)

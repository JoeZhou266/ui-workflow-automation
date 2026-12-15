from __future__ import annotations

from typing import Optional, Tuple

from playwright.sync_api import Browser, Page, Playwright

from src.core.enums import BrowserType
from src.core.logger import get_logger

logger = get_logger("driver_factory")


class DriverFactory:
    """Creates configured Playwright ``Browser``/``Page`` instances.

    Supports Chrome (default), Firefox, and Edge. Playwright manages its own
    browser binaries (via ``playwright install``) — there is no separate
    "driver binary" concept to configure, unlike Selenium's ChromeDriver/
    GeckoDriver/msedgedriver.
    """

    @classmethod
    def create(
        cls,
        playwright: Playwright,
        browser: str = BrowserType.CHROME,
        headless: bool = False,
        window_width: int = 1920,
        window_height: int = 1080,
        page_load_timeout: int = 30,
        explicit_wait_timeout: int = 10,
        binary_path: Optional[str] = None,
    ) -> Tuple[Browser, Page]:
        """Launch a browser and return ``(browser, page)``.

        Args:
            playwright: An active ``Playwright`` instance (from ``sync_playwright().start()``).
            browser: Browser name — ``'chrome'``, ``'firefox'``, or ``'edge'``.
            headless: Run without a visible browser window.
            window_width: Viewport width in pixels.
            window_height: Viewport height in pixels.
            page_load_timeout: Seconds before a navigation is considered timed out.
            explicit_wait_timeout: Seconds used as the default timeout for
                                    locator actions and ``expect()`` assertions.
            binary_path: Optional path to a specific browser binary (e.g. Chrome
                         Canary or a pinned CI build). If omitted, the browser
                         channel's default installed binary is used.

        Returns:
            A ``(Browser, Page)`` pair ready to use.
        """
        browser_type = BrowserType(browser.lower())
        logger.info(
            "Launching %s (headless=%s, %dx%d)",
            browser_type.value, headless, window_width, window_height,
        )

        engine, channel = cls._engine_and_channel(browser_type, playwright)
        launch_kwargs = {"headless": headless}
        if binary_path:
            launch_kwargs["executable_path"] = binary_path
        elif channel:
            launch_kwargs["channel"] = channel

        browser_instance = engine.launch(**launch_kwargs)
        context = browser_instance.new_context(
            viewport={"width": window_width, "height": window_height},
        )
        context.set_default_navigation_timeout(page_load_timeout * 1000)
        context.set_default_timeout(explicit_wait_timeout * 1000)
        page = context.new_page()

        return browser_instance, page

    @staticmethod
    def _engine_and_channel(
        browser_type: BrowserType, playwright: Playwright
    ) -> Tuple[object, Optional[str]]:
        if browser_type == BrowserType.CHROME:
            return playwright.chromium, "chrome"
        if browser_type == BrowserType.FIREFOX:
            return playwright.firefox, None
        if browser_type == BrowserType.EDGE:
            return playwright.chromium, "msedge"
        raise ValueError(f"Unsupported browser: {browser_type}")

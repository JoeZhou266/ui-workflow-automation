from __future__ import annotations

from types import TracebackType
from typing import Optional, Type

from playwright.sync_api import Browser, Playwright, sync_playwright

from src.core.config import AppConfig
from src.core.logger import get_logger
from src.driver.active_page import ActivePage
from src.driver.driver_factory import DriverFactory

logger = get_logger("driver_manager")


class DriverManager:
    """Context manager that owns the Playwright browser lifecycle.

    Usage::

        config = AppConfig()
        with DriverManager(config) as page:
            page.goto("https://example.com")
    """

    def __init__(self, config: AppConfig, binary_path: Optional[str] = None) -> None:
        self._config = config
        self._binary_path = binary_path or config.browser_binary_path
        self._playwright: Optional[Playwright] = None
        self._browser: Optional[Browser] = None
        self._active: Optional[ActivePage] = None

    def start(self) -> ActivePage:
        """Launch Playwright and the browser. Called automatically by the context manager."""
        self._playwright = sync_playwright().start()
        self._browser, page = DriverFactory.create(
            self._playwright,
            browser=self._config.browser,
            headless=self._config.headless,
            window_width=self._config.window_width,
            window_height=self._config.window_height,
            page_load_timeout=self._config.page_load_timeout,
            explicit_wait_timeout=self._config.explicit_wait_timeout,
            binary_path=self._binary_path,
        )
        self._active = ActivePage(page)
        logger.info("Browser started: %s", self._config.browser)
        return self._active

    def stop(self) -> None:
        """Tear down the browser and Playwright. Called automatically by the context manager."""
        try:
            if self._browser is not None:
                self._browser.close()
                logger.info("Browser stopped")
        except Exception as exc:
            logger.warning("Error during browser close: %s", exc)
        finally:
            self._browser = None
            self._active = None
            if self._playwright is not None:
                try:
                    self._playwright.stop()
                except Exception as exc:
                    logger.warning("Error during Playwright stop: %s", exc)
                finally:
                    self._playwright = None

    @property
    def driver(self) -> Optional[ActivePage]:
        return self._active

    def __enter__(self) -> ActivePage:
        return self.start()

    def __exit__(
        self,
        exc_type: Optional[Type[BaseException]],
        exc_val: Optional[BaseException],
        exc_tb: Optional[TracebackType],
    ) -> None:
        self.stop()

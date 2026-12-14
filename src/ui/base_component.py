from __future__ import annotations

from typing import List, Optional

from playwright.sync_api import Locator, Page

from src.core.logger import get_logger
from src.models.workflow_models import LocatorDefinition
from src.locators.locator_resolver import LocatorResolver
from src.ui.base_page import BasePage
from src.utils.screenshots import ScreenshotManager
from src.waits.wait_manager import WaitManager

logger = get_logger("base_component")


class BaseComponent(BasePage):
    """A section/component scoped to a container element.

    Extends :class:`BasePage` so all the same interaction helpers are
    available. Overriding ``_scope`` to the container's root ``Locator``
    means every inherited method (``find``, ``safe_click``,
    ``clear_and_type``, etc.) is automatically scoped to the component's DOM
    subtree when a root locator is provided.
    """

    def __init__(
        self,
        driver: Page,
        wait_manager: WaitManager,
        root_locator: Optional[LocatorDefinition] = None,
        screenshot_manager: Optional[ScreenshotManager] = None,
    ) -> None:
        super().__init__(driver, wait_manager, screenshot_manager)
        self._root_locator = root_locator
        self._root: Optional[Locator] = None

    def get_root(self) -> Optional[Locator]:
        """Return the container's root ``Locator``, or ``None`` if no root locator is set."""
        if self._root_locator is None:
            return None
        if self._root is None:
            self._root = LocatorResolver.resolve(self._root_locator, self._driver)
        return self._root

    @property
    def _scope(self):
        return self.get_root() or self._driver

    def find_in_root(self, locator: LocatorDefinition, name: str = "") -> Locator:
        """Find an element scoped to the component root container.

        Falls back to a page-level search if no root locator is configured.
        """
        return self.find(locator, name)

    def find_all_in_root(self, locator: LocatorDefinition) -> List[Locator]:
        """Find all elements scoped to the component root container."""
        return self.find_all(locator)

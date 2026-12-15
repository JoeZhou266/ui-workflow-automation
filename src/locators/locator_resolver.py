from __future__ import annotations

from typing import Union

from playwright.sync_api import Locator, Page

from src.core.exceptions import LocatorResolutionError
from src.models.workflow_models import LocatorDefinition

Scope = Union[Page, Locator]

# Maps JSON 'by' strings to a function building a Playwright Locator from a scope
_RESOLVERS = {
    "id": lambda scope, value: scope.locator(f'[id="{value}"]'),
    "name": lambda scope, value: scope.locator(f'[name="{value}"]'),
    "class_name": lambda scope, value: scope.locator(f".{value}"),
    "css_selector": lambda scope, value: scope.locator(value),
    "xpath": lambda scope, value: scope.locator(f"xpath={value}"),
    "link_text": lambda scope, value: scope.get_by_role("link", name=value, exact=True),
    "partial_link_text": lambda scope, value: scope.get_by_role("link", name=value, exact=False),
    "tag_name": lambda scope, value: scope.locator(value),
}


class LocatorResolver:
    """Translates :class:`LocatorDefinition` objects into Playwright ``Locator`` objects."""

    @staticmethod
    def resolve(locator: LocatorDefinition, scope: Scope, element_name: str = "") -> Locator:
        """Build a :class:`playwright.sync_api.Locator` from a :class:`LocatorDefinition`.

        Args:
            locator: The locator definition from JSON.
            scope: The ``Page`` (or ``ActivePage`` proxy, or parent ``Locator``
                   for root-scoped components) the locator is resolved
                   relative to.
            element_name: Optional name of the element for error context.

        Returns:
            A lazy ``Locator`` — resolving it does not query the DOM; every
            action/assertion performed on it re-queries automatically.

        Raises:
            LocatorResolutionError: If the ``by`` value is not recognised.
        """
        by_key = locator.by.lower().strip()
        build = _RESOLVERS.get(by_key)
        if build is None:
            raise LocatorResolutionError(by=locator.by, element_name=element_name)
        return build(scope, locator.value)

    @staticmethod
    def supported_strategies() -> list[str]:
        """Return the list of supported locator strategy names."""
        return list(_RESOLVERS.keys())

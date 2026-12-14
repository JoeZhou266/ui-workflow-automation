"""Unit tests for LocatorResolver — no browser required."""
from __future__ import annotations

import pytest
from unittest.mock import MagicMock

from src.locators.locator_resolver import LocatorResolver
from src.models.workflow_models import LocatorDefinition


@pytest.fixture
def mock_scope():
    """A stand-in for a Playwright Page/Locator — just records how it was called."""
    scope = MagicMock()
    scope.locator.return_value = "resolved-locator"
    scope.get_by_role.return_value = "resolved-role-locator"
    return scope


class TestLocatorResolver:
    @pytest.mark.parametrize("by,expected_call", [
        ("id", ('[id="selector"]',)),
        ("name", ('[name="selector"]',)),
        ("class_name", (".selector",)),
        ("css_selector", ("selector",)),
        ("xpath", ("xpath=selector",)),
        ("tag_name", ("selector",)),
    ])
    def test_resolve_locator_strategies(self, mock_scope, by, expected_call):
        locator = LocatorDefinition(by=by, value="selector")
        result = LocatorResolver.resolve(locator, mock_scope)
        mock_scope.locator.assert_called_once_with(*expected_call)
        assert result == "resolved-locator"

    def test_resolve_link_text_uses_get_by_role_exact(self, mock_scope):
        locator = LocatorDefinition(by="link_text", value="Click here")
        result = LocatorResolver.resolve(locator, mock_scope)
        mock_scope.get_by_role.assert_called_once_with("link", name="Click here", exact=True)
        assert result == "resolved-role-locator"

    def test_resolve_partial_link_text_uses_get_by_role_inexact(self, mock_scope):
        locator = LocatorDefinition(by="partial_link_text", value="Click")
        result = LocatorResolver.resolve(locator, mock_scope)
        mock_scope.get_by_role.assert_called_once_with("link", name="Click", exact=False)
        assert result == "resolved-role-locator"

    def test_resolve_preserves_css_selector_value(self, mock_scope):
        locator = LocatorDefinition(by="css_selector", value=".my-class > input[type='text']")
        LocatorResolver.resolve(locator, mock_scope)
        mock_scope.locator.assert_called_once_with(".my-class > input[type='text']")

    def test_supported_strategies_returns_list(self):
        strategies = LocatorResolver.supported_strategies()
        assert isinstance(strategies, list)
        assert "id" in strategies
        assert "css_selector" in strategies
        assert "xpath" in strategies

    def test_invalid_locator_raises_at_model_validation(self):
        """LocatorDefinition itself rejects unknown strategies."""
        from pydantic import ValidationError
        with pytest.raises(ValidationError):
            LocatorDefinition(by="data-testid", value="x")

    def test_id_locator_resolves_correctly(self, mock_scope):
        loc = LocatorDefinition(by="id", value="username")
        LocatorResolver.resolve(loc, mock_scope)
        mock_scope.locator.assert_called_once_with('[id="username"]')

    def test_xpath_locator(self, mock_scope):
        locator = LocatorDefinition(by="xpath", value="//div[@class='foo']//input")
        LocatorResolver.resolve(locator, mock_scope)
        mock_scope.locator.assert_called_once_with("xpath=//div[@class='foo']//input")

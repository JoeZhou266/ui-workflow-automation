"""Unit tests for LocatorResolver — no browser required."""
from __future__ import annotations

import pytest
from unittest.mock import MagicMock, patch

from src.locators.locator_resolver import LocatorResolver
from src.models.workflow_models import ElementDefinition, LocatorDefinition
from src.core.enums import ActionType, ElementType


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


# ---------------------------------------------------------------------------
# Phase 21 — LP-06..LP-09: ActionFactory integration with locator param resolution
# ---------------------------------------------------------------------------


class TestLocatorResolverWithParams:
    """LP-06..LP-09: ActionFactory._resolve_locator integration — seam is option (b).

    Tests the FULL wiring through ActionFactory._resolve_locator (upstream seam).
    Per the seam decision in 21-01-PLAN.md, option (b) is used: resolve in ActionFactory,
    NOT via a params kwarg on LocatorResolver.resolve (that signature does not exist here).
    """

    def _make_element(self, locator_value: str, by: str = "id") -> ElementDefinition:
        """Build a minimal ElementDefinition with the given locator value."""
        return ElementDefinition(
            name="test_element",
            type=ElementType.BUTTON,
            action=ActionType.CLICK,
            locator=LocatorDefinition(by=by, value=locator_value),
        )

    # LP-06: _resolve_locator returns resolved LocatorDefinition with expanded value
    def test_resolve_locator_expands_full_token(self):
        """LP-06: ActionFactory._resolve_locator expands full-value ${company_code} from params."""
        from src.actions.action_factory import ActionFactory

        mock_page = MagicMock()
        mock_wm = MagicMock()
        factory = ActionFactory(mock_page, mock_wm, params={"company_code": "ACME"})

        locator = LocatorDefinition(by="id", value="${company_code}")
        resolved = factory._resolve_locator(locator)
        assert resolved.value == "ACME"
        assert resolved.by == "id"

    # LP-07: _resolve_locator with no params returns the SAME object (identity)
    def test_resolve_locator_no_params_returns_identity(self):
        """LP-07: With empty params dict, _resolve_locator returns the same locator object."""
        from src.actions.action_factory import ActionFactory

        mock_page = MagicMock()
        mock_wm = MagicMock()
        factory = ActionFactory(mock_page, mock_wm, params={})

        locator = LocatorDefinition(by="id", value="static_id")
        result = factory._resolve_locator(locator)
        # No params → must return the same object (zero allocation)
        assert result is locator

    # LP-07 (no tokens): selector without tokens, params present → same object
    def test_resolve_locator_no_token_returns_identity(self):
        """LP-07: Selector without ${...} tokens returns the same locator object even with params."""
        from src.actions.action_factory import ActionFactory

        mock_page = MagicMock()
        mock_wm = MagicMock()
        factory = ActionFactory(mock_page, mock_wm, params={"company_code": "ACME"})

        locator = LocatorDefinition(by="id", value="static_id")
        result = factory._resolve_locator(locator)
        assert result is locator

    # LP-08: unknown token raises ValueError
    def test_resolve_locator_unknown_token_raises(self):
        """LP-08: Unknown ${token} in locator raises ValueError matching 'Unknown locator param'."""
        from src.actions.action_factory import ActionFactory

        mock_page = MagicMock()
        mock_wm = MagicMock()
        factory = ActionFactory(mock_page, mock_wm, params={})

        locator = LocatorDefinition(by="id", value="${missing_param}")
        with pytest.raises(ValueError, match="Unknown locator param"):
            factory._resolve_locator(locator)

    # LP-09: run()-level test — element passed to execute carries resolved locator value
    def test_run_passes_resolved_element_to_execute(self):
        """LP-09: factory.run() ensures the element passed to execute has the resolved locator value."""
        from src.actions.action_factory import ActionFactory

        mock_page = MagicMock()
        mock_page.is_visible.return_value = True
        mock_wm = MagicMock()
        factory = ActionFactory(mock_page, mock_wm, params={"company_code": "ACME"})

        element = self._make_element("${company_code}", by="id")

        executed_elements = []

        def capture_execute(elem, val):
            executed_elements.append(elem)

        with patch.object(factory._executor, "execute", side_effect=capture_execute):
            factory.run(element)

        assert len(executed_elements) == 1
        assert executed_elements[0].locator.value == "ACME"

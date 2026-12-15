"""Unit tests for BasePage.select_radio() using a mocked Playwright Locator."""
from __future__ import annotations

from unittest.mock import MagicMock, patch
import pytest

from src.models.workflow_models import LocatorDefinition


def _make_locator(by: str = "id", value: str = "radio-el") -> LocatorDefinition:
    return LocatorDefinition(by=by, value=value)


def _make_page():
    """Return a minimal BasePage that exercises the real select_radio implementation."""
    from src.ui.base_page import BasePage

    driver = MagicMock()
    wm = MagicMock()
    screenshots = MagicMock()

    with patch("src.ui.base_page.WaitManager"):
        page = BasePage.__new__(BasePage)
        page._driver = driver
        page._wm = wm
        page._screenshots = screenshots
        return page


class TestSelectRadio:
    def test_calls_check_on_resolved_locator(self):
        """select_radio must call Locator.check() — idempotent in Playwright,
        so no is_selected()/click() guard is needed here."""
        page = _make_page()
        mock_el = MagicMock()
        page.wait_for_visible = MagicMock(return_value=mock_el)

        locator = _make_locator()
        page.select_radio(locator)

        page.wait_for_visible.assert_called_once_with(locator)
        mock_el.check.assert_called_once()
        mock_el.click.assert_not_called()

    def test_calls_wait_for_visible_before_dom_interaction(self):
        """select_radio must call wait_for_visible(locator) before any DOM interaction."""
        page = _make_page()
        call_order = []

        mock_el = MagicMock()
        mock_el.check.side_effect = lambda: call_order.append("check")

        def mock_wait_for_visible(loc):
            call_order.append("wait_for_visible")
            return mock_el

        page.wait_for_visible = mock_wait_for_visible

        page.select_radio(_make_locator())

        assert call_order == ["wait_for_visible", "check"]

    def test_signature_name_optional_returns_none(self):
        """select_radio(locator, name='') -> None: name is optional, return is None."""
        page = _make_page()
        mock_el = MagicMock()
        page.wait_for_visible = MagicMock(return_value=mock_el)

        locator = _make_locator()
        result = page.select_radio(locator, name="My Radio")

        assert result is None

    def test_name_and_value_builds_css_selector(self):
        """When locator.by=='name' and value is set, wait_for_visible receives a
        CSS selector locator: input[type="radio"][name="..."][value="..."]."""
        page = _make_page()
        mock_el = MagicMock()
        captured = {}

        def capture_locator(loc):
            captured["loc"] = loc
            return mock_el

        page.wait_for_visible = capture_locator

        locator = _make_locator(by="name", value="gender")
        page.select_radio(locator, value="female")

        assert captured["loc"].by == "css_selector"
        assert 'name="gender"' in captured["loc"].value
        assert 'value="female"' in captured["loc"].value
        assert 'input[type="radio"]' in captured["loc"].value
        mock_el.check.assert_called_once()

    def test_name_locator_without_value_uses_locator_directly(self):
        """When locator.by=='name' but value is empty, uses the original locator."""
        page = _make_page()
        mock_el = MagicMock()
        page.wait_for_visible = MagicMock(return_value=mock_el)

        locator = _make_locator(by="name", value="gender")
        page.select_radio(locator)

        page.wait_for_visible.assert_called_once_with(locator)

    def test_non_name_locator_with_value_uses_locator_directly(self):
        """When locator.by!='name', value param is ignored and original locator is used."""
        page = _make_page()
        mock_el = MagicMock()
        page.wait_for_visible = MagicMock(return_value=mock_el)

        locator = _make_locator(by="id", value="radio-female")
        page.select_radio(locator, value="female")

        page.wait_for_visible.assert_called_once_with(locator)

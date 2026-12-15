"""Unit tests for BasePage._select_first_valid_option() and select_dropdown first_valid sentinel."""
from __future__ import annotations

from unittest.mock import MagicMock
import pytest

from src.models.workflow_models import LocatorDefinition
from src.ui.base_page import BasePage
from src.core.exceptions import ElementActionError


def _make_locator(by: str = "id", value: str = "sel-el") -> LocatorDefinition:
    return LocatorDefinition(by=by, value=value)


def _make_mock_option(value_attr):
    """Returns a mock <option> Locator with given get_attribute('value') return."""
    opt = MagicMock()
    opt.get_attribute.side_effect = lambda attr: value_attr if attr == "value" else None
    return opt


def _make_page_with_options(value_attrs):
    """Return a BasePage whose locator resolution yields a select Locator.

    ``select_dropdown`` resolves its locator directly via
    ``LocatorResolver.resolve(locator, self._scope, name)`` — it never calls
    ``wait_for_visible``. For the default "id" strategy, that resolver calls
    ``scope.locator(...)``, so wiring ``page._driver.locator`` reaches it
    without patching any global (no unstopped-patch leak across tests). The
    mock select locator's .locator("option") returns a Locator-like mock
    whose .count()/.nth(i) expose the given option values in DOM order.
    """
    page = BasePage.__new__(BasePage)
    page._driver = MagicMock()
    page._wm = MagicMock()
    page._screenshots = MagicMock()

    mock_options = [_make_mock_option(v) for v in value_attrs]
    options_locator = MagicMock()
    options_locator.count.return_value = len(mock_options)
    options_locator.nth.side_effect = lambda i: mock_options[i]

    mock_select_locator = MagicMock()
    mock_select_locator.locator.return_value = options_locator

    page._driver.locator.return_value = mock_select_locator

    return page, mock_options, mock_select_locator


class TestSelectFirstValid:
    def test_selects_first_non_empty_value_option(self):
        """FV-01: options [None, '', 'real'] — select_option called once with that value."""
        page, opts, select_locator = _make_page_with_options([None, "", "real"])
        locator = _make_locator()

        page.select_dropdown(locator, "index", "first_valid", "my-select")

        select_locator.select_option.assert_called_once_with(value="real")

    def test_sentinel_case_insensitive(self):
        """FV-02: 'FIRST_VALID' and 'First_Valid' both reach the helper without ValueError."""
        for sentinel in ("FIRST_VALID", "First_Valid"):
            page, opts, select_locator = _make_page_with_options(["real"])
            locator = _make_locator()

            # Must not raise ValueError (which int("first_valid") would) and must select
            page.select_dropdown(locator, "index", sentinel, "my-select")
            select_locator.select_option.assert_called_once_with(value="real")

    def test_whitespace_value_skipped(self):
        """FV-03: option with value='   ' is skipped; second option is selected."""
        page, opts, select_locator = _make_page_with_options(["   ", "real"])
        locator = _make_locator()

        page.select_dropdown(locator, "index", "first_valid", "my-select")

        select_locator.select_option.assert_called_once_with(value="real")

    def test_empty_string_value_skipped(self):
        """FV-04: option with value='' is skipped; second option is selected."""
        page, opts, select_locator = _make_page_with_options(["", "real"])
        locator = _make_locator()

        page.select_dropdown(locator, "index", "first_valid", "my-select")

        select_locator.select_option.assert_called_once_with(value="real")

    def test_none_value_attribute_skipped(self):
        """FV-05: option returning None from get_attribute is skipped without AttributeError."""
        page, opts, select_locator = _make_page_with_options([None, "real"])
        locator = _make_locator()

        # Must not raise AttributeError (None.strip() would blow up without guard)
        page.select_dropdown(locator, "index", "first_valid", "my-select")

        select_locator.select_option.assert_called_once_with(value="real")

    def test_no_valid_option_raises(self):
        """FV-06: when all options are invalid, ElementActionError is raised."""
        page, opts, select_locator = _make_page_with_options([None, "", "   "])

        with pytest.raises(ElementActionError, match="non-empty value attribute"):
            page._select_first_valid_option(select_locator, "my-select")

    def test_dispatch_passes_sentinel_to_select_dropdown(self):
        """FV-08: ElementActions.execute() passes 'first_valid' string unchanged to select_dropdown."""
        from src.actions.element_actions import ElementActions
        from src.core.enums import ActionType, ElementType
        from src.models.workflow_models import ElementDefinition

        mock_page = MagicMock()
        mock_wm = MagicMock()
        executor = ElementActions(mock_page, mock_wm)

        el = ElementDefinition(
            name="my-select",
            type=ElementType.SELECT,
            action=ActionType.SELECT_BY_INDEX,
            locator=_make_locator(),
            value="first_valid",
        )
        executor.execute(el, value="first_valid")

        mock_page.select_dropdown.assert_called_once_with(
            el.locator, "index", "first_valid", el.name
        )

    def test_first_valid_in_dom_order(self):
        """FV-09: first qualifying option ('a') is selected, NOT the last ('b')."""
        page, opts, select_locator = _make_page_with_options(["a", "b"])
        locator = _make_locator()

        page.select_dropdown(locator, "index", "first_valid", "my-select")

        select_locator.select_option.assert_called_once_with(value="a")

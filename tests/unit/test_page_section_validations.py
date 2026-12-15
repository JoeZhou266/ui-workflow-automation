"""Unit tests for page/section-level post-execution validations — no browser required.

Covers project/Validate-elements-after-page-execution.md:
  - AssertionDefinition.name / on_fail are additive, backward-compatible fields
  - SectionDefinition.validations / PageDefinition.validations
  - WorkflowEngine._run_validations: resolution path, StepResult recording,
    FailurePhase.ASSERTION tagging, and on_fail continue/abort branching
  - _run_section / _run_page wiring, and run()'s single WorkflowAbortSignal catch
"""
from __future__ import annotations

from unittest.mock import MagicMock, patch
import pytest

from src.core.enums import ActionType, FailurePhase, StepStatus, WaitConditionType
from src.core.exceptions import WaitTimeoutError, WorkflowAbortSignal
from src.models.workflow_models import (
    AssertionDefinition,
    LocatorDefinition,
    PageDefinition,
    SectionDefinition,
    TabDefinition,
    WorkflowDefinition,
)
from src.workflow.execution_context import ExecutionContext
from src.workflow.workflow_engine import WorkflowEngine


def _make_locator(value: str = "result") -> LocatorDefinition:
    return LocatorDefinition(by="id", value=value)


def _make_assertion(**kwargs) -> AssertionDefinition:
    defaults = dict(condition=WaitConditionType.VISIBLE, locator=_make_locator(), timeout=5)
    defaults.update(kwargs)
    return AssertionDefinition(**defaults)


def _make_engine(definition: WorkflowDefinition | None = None) -> WorkflowEngine:
    """Build a WorkflowEngine with a MagicMock driver — mirrors test_index_expansion.py."""
    driver = MagicMock()
    if definition is None:
        definition = WorkflowDefinition(
            workflow_name="TestWorkflow", start_url="https://example.com", tabs=[],
        )
    with patch("src.workflow.workflow_engine.WaitManager") as mock_wm_cls:
        mock_wm_cls.return_value = MagicMock()
        with patch("src.workflow.workflow_engine.ScreenshotManager"):
            with patch("src.workflow.workflow_engine.BasePage"):
                with patch("src.workflow.workflow_engine.Navigator"):
                    engine = WorkflowEngine(driver=driver, definition=definition)
    return engine


def _ctx() -> ExecutionContext:
    return ExecutionContext(
        workflow_name="TestWorkflow", tab_name="Tab1", page_name="Page1", section_name="Section1",
    )


class TestAssertionDefinitionNewFields:
    def test_name_defaults_to_none(self):
        assertion = _make_assertion()
        assert assertion.name is None

    def test_on_fail_defaults_to_continue(self):
        assertion = _make_assertion()
        assert assertion.on_fail == "continue"

    def test_name_and_on_fail_accept_explicit_values(self):
        assertion = _make_assertion(name="Login succeeded", on_fail="abort")
        assert assertion.name == "Login succeeded"
        assert assertion.on_fail == "abort"

    def test_on_fail_rejects_unknown_value(self):
        from pydantic import ValidationError
        with pytest.raises(ValidationError):
            _make_assertion(on_fail="retry")

    def test_existing_per_element_assertion_json_unaffected(self):
        """Backward compatibility: an AssertionDefinition built the old way
        (no name/on_fail keys at all) still validates with the new defaults."""
        assertion = AssertionDefinition(condition=WaitConditionType.TEXT_CONTAINS, text_expected="OK")
        assert assertion.name is None
        assert assertion.on_fail == "continue"


class TestSectionAndPageValidationsField:
    def test_section_validations_defaults_to_none(self):
        section = SectionDefinition(name="S", order=1)
        assert section.validations is None

    def test_page_validations_defaults_to_none(self):
        page = PageDefinition(name="P", order=1)
        assert page.validations is None

    def test_section_accepts_validations_list(self):
        section = SectionDefinition(name="S", order=1, validations=[_make_assertion()])
        assert len(section.validations) == 1

    def test_page_accepts_validations_list(self):
        page = PageDefinition(name="P", order=1, validations=[_make_assertion()])
        assert len(page.validations) == 1


class TestRunValidations:
    def test_no_validations_is_a_noop(self):
        engine = _make_engine()
        engine._run_validations(None, _ctx())
        assert engine._collector.summary().total == 0

    def test_passing_validation_records_pass_with_assert_only_action(self):
        engine = _make_engine()
        engine._wm.wait_for_condition.return_value = None
        engine._run_validations([_make_assertion(name="Check result")], _ctx())

        summary = engine._collector.summary()
        assert summary.total == 1
        assert summary.passed == 1
        assert summary.steps[0].action == ActionType.ASSERT_ONLY
        assert summary.steps[0].element_name == "Check result"

    def test_failing_validation_continue_records_fail_and_does_not_raise(self):
        engine = _make_engine()
        engine._wm.wait_for_condition.side_effect = WaitTimeoutError(condition="visible", timeout=5)

        engine._run_validations([_make_assertion(name="Check result", on_fail="continue")], _ctx())

        summary = engine._collector.summary()
        assert summary.total == 1
        assert summary.failed == 1
        assert summary.steps[0].failure_phase == FailurePhase.ASSERTION
        assert summary.steps[0].action == ActionType.ASSERT_ONLY

    def test_failing_validation_default_on_fail_is_continue(self):
        """on_fail left unset must behave identically to explicit 'continue'."""
        engine = _make_engine()
        engine._wm.wait_for_condition.side_effect = WaitTimeoutError(condition="visible", timeout=5)

        engine._run_validations([_make_assertion(name="Check result")], _ctx())  # no on_fail kwarg

        assert engine._collector.summary().failed == 1  # did not raise

    def test_failing_validation_abort_raises_after_recording_fail(self):
        engine = _make_engine()
        engine._wm.wait_for_condition.side_effect = WaitTimeoutError(condition="visible", timeout=5)

        with pytest.raises(WorkflowAbortSignal):
            engine._run_validations([_make_assertion(name="Critical check", on_fail="abort")], _ctx())

        summary = engine._collector.summary()
        assert summary.total == 1
        assert summary.failed == 1
        assert summary.steps[0].failure_phase == FailurePhase.ASSERTION
        assert summary.steps[0].element_name == "Critical check"

    def test_passing_validation_before_failing_abort_both_recorded(self):
        """Multiple validations: an abort stops at the failing one but earlier
        passing validations in the same list are still recorded."""
        engine = _make_engine()
        engine._wm.wait_for_condition.side_effect = [None, WaitTimeoutError(condition="visible", timeout=5)]

        validations = [
            _make_assertion(name="First check"),
            _make_assertion(name="Second check", on_fail="abort"),
        ]
        with pytest.raises(WorkflowAbortSignal):
            engine._run_validations(validations, _ctx())

        summary = engine._collector.summary()
        assert summary.total == 2
        assert summary.passed == 1
        assert summary.failed == 1

    def test_unnamed_validation_synthesizes_label_from_condition_and_locator(self):
        engine = _make_engine()
        engine._wm.wait_for_condition.return_value = None
        engine._run_validations([_make_assertion()], _ctx())  # no name

        element_name = engine._collector.summary().steps[0].element_name
        assert "visible" in element_name
        assert "result" in element_name  # the locator value

    def test_unnamed_validation_without_locator_falls_back_to_condition_only(self):
        engine = _make_engine()
        engine._wm.wait_for_condition.return_value = None
        assertion = AssertionDefinition(condition=WaitConditionType.URL_CONTAINS, text_expected="/done")
        engine._run_validations([assertion], _ctx())

        assert engine._collector.summary().steps[0].element_name == "url_contains"


class TestSectionAndPageWiring:
    def test_run_section_invokes_validations_after_elements(self):
        engine = _make_engine()
        engine._wm.wait_for_condition.return_value = None
        section = SectionDefinition(name="Section1", order=1, validations=[_make_assertion(name="Post-section check")])

        with patch("src.workflow.workflow_engine.DynamicSection"):
            engine._run_section(section, _ctx())

        names = [s.element_name for s in engine._collector.summary().steps]
        assert "Post-section check" in names

    def test_run_section_validations_use_real_section_name(self):
        engine = _make_engine()
        engine._wm.wait_for_condition.return_value = None
        section = SectionDefinition(name="Section1", order=1, validations=[_make_assertion(name="Post-section check")])

        with patch("src.workflow.workflow_engine.DynamicSection"):
            engine._run_section(section, _ctx())

        assert engine._collector.summary().steps[0].section_name == "Section1"

    def test_run_page_invokes_validations_after_sections(self):
        engine = _make_engine()
        engine._wm.wait_for_condition.return_value = None
        page = PageDefinition(
            name="Page1", order=1, sections=[],
            validations=[_make_assertion(name="Post-page check")],
        )
        ctx = ExecutionContext(workflow_name="TestWorkflow", tab_name="Tab1")

        with patch("src.workflow.workflow_engine.DynamicPage") as mock_dyn_page_cls:
            mock_dyn_page_cls.return_value.ensure_ready.return_value = None
            engine._run_page(page, ctx.at_page(page.name))

        names = [s.element_name for s in engine._collector.summary().steps]
        assert "Post-page check" in names

    def test_run_page_validations_use_sentinel_section_name(self):
        engine = _make_engine()
        engine._wm.wait_for_condition.return_value = None
        page = PageDefinition(
            name="Page1", order=1, sections=[],
            validations=[_make_assertion(name="Post-page check")],
        )
        ctx = ExecutionContext(workflow_name="TestWorkflow", tab_name="Tab1")

        with patch("src.workflow.workflow_engine.DynamicPage") as mock_dyn_page_cls:
            mock_dyn_page_cls.return_value.ensure_ready.return_value = None
            engine._run_page(page, ctx.at_page(page.name))

        assert engine._collector.summary().steps[0].section_name == "<validations>"


class TestRunLevelAbort:
    def _definition_with_two_tabs(self, first_tab_validations):
        return WorkflowDefinition(
            workflow_name="AbortWF",
            start_url="https://example.com",
            tabs=[
                TabDefinition(
                    name="TabA", order=1,
                    pages=[PageDefinition(
                        name="PageA", order=1, sections=[],
                        validations=first_tab_validations,
                    )],
                ),
                TabDefinition(
                    name="TabB", order=2,
                    pages=[PageDefinition(
                        name="PageB", order=1, sections=[],
                        # A trivial validation so TabB leaves a StepResult trail —
                        # proof it ran, distinct from "ran but produced nothing".
                        validations=[_make_assertion(name="TabB ran")],
                    )],
                ),
            ],
        )

    def test_abort_in_first_tab_skips_second_tab(self):
        definition = self._definition_with_two_tabs(
            first_tab_validations=[_make_assertion(name="Critical", on_fail="abort")]
        )
        engine = _make_engine(definition)
        engine._wm.wait_for_condition.side_effect = WaitTimeoutError(condition="visible", timeout=5)

        with patch("src.workflow.workflow_engine.DynamicPage") as mock_dyn_page_cls:
            mock_dyn_page_cls.return_value.ensure_ready.return_value = None
            summary = engine.run()

        tab_names = {s.tab_name for s in summary.steps}
        assert tab_names == {"TabA"}  # TabB never ran

    def test_abort_still_produces_a_finished_summary(self):
        definition = self._definition_with_two_tabs(
            first_tab_validations=[_make_assertion(name="Critical", on_fail="abort")]
        )
        engine = _make_engine(definition)
        engine._wm.wait_for_condition.side_effect = WaitTimeoutError(condition="visible", timeout=5)

        with patch("src.workflow.workflow_engine.DynamicPage") as mock_dyn_page_cls:
            mock_dyn_page_cls.return_value.ensure_ready.return_value = None
            summary = engine.run()

        assert summary.start_time is not None
        assert summary.end_time is not None
        assert summary.failed == 1
        assert summary.steps[0].status == StepStatus.FAILED

    def test_continue_on_fail_runs_both_tabs(self):
        definition = self._definition_with_two_tabs(
            first_tab_validations=[_make_assertion(name="Non-critical")]  # default continue
        )
        engine = _make_engine(definition)
        engine._wm.wait_for_condition.side_effect = WaitTimeoutError(condition="visible", timeout=5)

        with patch("src.workflow.workflow_engine.DynamicPage") as mock_dyn_page_cls:
            mock_dyn_page_cls.return_value.ensure_ready.return_value = None
            summary = engine.run()

        tab_names = {s.tab_name for s in summary.steps}
        assert tab_names == {"TabA", "TabB"}

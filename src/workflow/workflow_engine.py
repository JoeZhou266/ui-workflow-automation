from __future__ import annotations

import time
from typing import List, Optional

from playwright.sync_api import Page

from src.actions.action_factory import ActionFactory
from src.actions.value_resolver import resolve_dynamic_value
from src.core.constants import INDEX_PARAM_NAME, INDEX_TOKEN
from src.core.enums import ActionType, FailurePhase
from src.core.exceptions import (
    ElementActionError,
    PageLoadError,
    SkipElementSignal,
    WaitTimeoutError,
    WorkflowAbortSignal,
)
from src.core.logger import get_logger
from src.models.element_models import ExecutionSummary
from src.models.workflow_models import (
    AssertionDefinition,
    ElementDefinition,
    PageDefinition,
    SectionDefinition,
    TabDefinition,
    WaitConditionDefinition,
    WorkflowDefinition,
)
from src.ui.base_page import BasePage
from src.ui.pages.dynamic_page import DynamicPage
from src.ui.sections.dynamic_section import DynamicSection
from src.utils.screenshots import ScreenshotManager
from src.waits.wait_manager import WaitManager
from src.workflow.execution_context import ExecutionContext
from src.workflow.navigator import Navigator
from src.workflow.result_collector import ResultCollector

logger = get_logger("workflow_engine")


class WorkflowEngine:
    """Orchestrates the complete workflow: tabs → pages → sections → elements.

    Responsibilities:
    - Load and validate (caller's job, but accepts already-validated model)
    - Navigate to start URL
    - Iterate hierarchy in declared order
    - Wait for page readiness at each page transition
    - Dispatch pre_wait → action → post_wait for each element
    - Collect step results and capture screenshots on failure
    - Return an :class:`ExecutionSummary`
    """

    def __init__(
        self,
        driver: Page,
        definition: WorkflowDefinition,
        base_url: str = "",
        default_wait_timeout: int = 10,
        screenshots_dir: str = "reports/screenshots",
    ) -> None:
        self._driver = driver
        self._definition = definition
        self._screenshots = ScreenshotManager(screenshots_dir)
        self._wm = WaitManager(driver, default_timeout=default_wait_timeout)
        self._page = BasePage(driver, self._wm, self._screenshots)
        self._navigator = Navigator(driver, base_url)
        self._collector = ResultCollector(definition.workflow_name)
        self._params: dict = {
            p.name: resolve_dynamic_value(p.value)
            for p in (self._definition.parameters or [])
        }

    def run(self) -> ExecutionSummary:
        """Execute the full workflow and return the result summary."""
        self._collector.start()
        ctx = ExecutionContext(workflow_name=self._definition.workflow_name)

        logger.info("=== Workflow START: %s ===", self._definition.workflow_name)
        self._navigator.open_start_url(self._definition.start_url)

        for tab in self._definition.ordered_tabs:
            try:
                self._run_tab(tab, ctx.at_tab(tab.name))
            except WorkflowAbortSignal as exc:
                logger.warning("=== Workflow ABORTED: %s ===", exc)
                break

        self._collector.finish()
        logger.info("=== Workflow END: %s ===", self._definition.workflow_name)
        return self._collector.summary()

    # ------------------------------------------------------------------
    # Hierarchy traversal
    # ------------------------------------------------------------------

    def _run_tab(self, tab: TabDefinition, ctx: ExecutionContext) -> None:
        logger.info("[Tab] %s", tab.name)
        for page in tab.ordered_pages:
            self._run_page(page, ctx.at_page(page.name))

    def _run_page(self, page: PageDefinition, ctx: ExecutionContext) -> None:
        logger.info("[Page] %s", page.name)
        dyn_page = DynamicPage(self._driver, self._wm, page, self._screenshots)

        try:
            dyn_page.ensure_ready(tab_name=ctx.tab_name)
        except PageLoadError as exc:
            screenshot = self._page.take_screenshot(f"page_load_error_{page.name}")
            logger.error("[Page] Load failed for '%s': %s", page.name, exc)
            # Record all elements in this page as failed-skipped
            for section in page.ordered_sections:
                for element in section.elements:
                    elem_ctx = ctx.at_section(section.name).at_element(element.name)
                    self._collector.record_fail(
                        elem_ctx,
                        element.action,
                        str(exc),
                        failure_phase=FailurePhase.PAGE_LOAD,
                        screenshot_path=screenshot,
                    )
            return

        for section in page.ordered_sections:
            self._run_section(section, ctx.at_section(section.name))

        # Page-level validations run once every section on this page has
        # finished (including each section's own validations below). No
        # natural section to attribute these to, so they're recorded under
        # the "<validations>" sentinel section name.
        self._run_validations(page.validations, ctx.at_section("<validations>"))

    def _run_section(self, section: SectionDefinition, ctx: ExecutionContext) -> None:
        logger.info("[Section] %s", section.name)
        dyn_section = DynamicSection(self._driver, self._wm, section, self._screenshots)

        for element in section.elements:
            if element.index_range is None:
                # Single-element behavior, unchanged (no-regression).
                self._run_element(element, dyn_section, ctx.at_element(element.name))
            else:
                # index_range loop expansion: one declared element -> N per-index runs.
                start, end = element.index_range
                locator_value = element.locator.value if element.locator else None
                # Warn (do not raise) when ${index} is set but appears nowhere it can take
                # effect — every iteration would otherwise target the same element (Pitfall 4).
                if INDEX_TOKEN not in element.name and (
                    locator_value is None or INDEX_TOKEN not in locator_value
                ):
                    logger.warning(
                        "[Group] Element '%s' has index_range=%s but no '%s' token in "
                        "name or locator.value — every iteration targets the same element.",
                        element.name, element.index_range, INDEX_TOKEN,
                    )
                for i in range(start, end + 1):
                    # NEVER mutate self._params (Pitfall 1) — build a per-iteration copy.
                    # INDEX_PARAM_NAME intentionally remains in merged_params as a downstream
                    # backstop: a full-token value "${index}" is resolved by the action layer
                    # via these params (WR-03/WR-04). The reserved-name guard
                    # (RESERVED_PARAM_NAMES) ensures no author param can collide with it.
                    merged_params = {**self._params, INDEX_PARAM_NAME: str(i)}
                    # WR-04: single helper substitutes ${index} uniformly across name,
                    # locator.value, and value (substring replace) so the three never drift.
                    # model_copy does not re-run validators (Pitfall 3) — intentional and safe
                    # because substitution only injects a stringified integer (IN-01).
                    concrete_elem = self._substitute_index(element, i)
                    concrete_name = concrete_elem.name
                    # The same (post-substitution) value applies to all indices unless the
                    # value itself carries ${index} (D-05); a future phase may index a
                    # per-index value list (D-06 — additive, not implemented now).
                    logger.info("[Group] %s (index=%d)", concrete_name, i)
                    self._run_element(
                        concrete_elem, dyn_section, ctx.at_element(concrete_name),
                        params_override=merged_params,
                    )

        # Section-level validations run once every element above (including
        # any index_range expansion) has executed. ctx is already scoped to
        # this section, so these are recorded under the section's own name.
        self._run_validations(section.validations, ctx)

    @staticmethod
    def _substitute_index(element: ElementDefinition, i: int) -> ElementDefinition:
        """Return a concrete copy of *element* with ``${index}`` replaced by *i*.

        WR-04: single substitution site for name, locator.value, and value so the three
        cannot diverge on future edits. Uses substring ``.replace`` uniformly. Only string
        fields carrying the token are touched (non-string ``value`` passes through). The
        returned copy is built via ``model_copy`` which does NOT re-run validators
        (Pitfall 3); this is safe because substitution only injects a stringified int and
        therefore cannot violate any model invariant (IN-01).
        """
        token = INDEX_TOKEN
        idx = str(i)
        update: dict = {"name": element.name.replace(token, idx)}
        locator_value = element.locator.value if element.locator else None
        if isinstance(locator_value, str) and token in locator_value:
            update["locator"] = element.locator.model_copy(
                update={"value": locator_value.replace(token, idx)}
            )
        if isinstance(element.value, str) and token in element.value:
            update["value"] = element.value.replace(token, idx)
        return element.model_copy(update=update)

    def _run_element(
        self,
        element: ElementDefinition,
        section: DynamicSection,
        ctx: ExecutionContext,
        params_override: dict | None = None,
    ) -> None:
        logger.info(
            "[Element] %s | action=%s type=%s",
            element.name, element.action.value, element.type.value,
        )
        # params_override carries the per-index merged params for loop expansion;
        # default None keeps all existing callers backward-compatible (no-regression).
        params = params_override if params_override is not None else self._params
        factory = ActionFactory(section, self._wm, params=params)
        start_ms = time.monotonic()

        try:
            factory.run(element)
            duration_ms = (time.monotonic() - start_ms) * 1000
            self._collector.record_pass(ctx, element.action, duration_ms=duration_ms)

        except SkipElementSignal as exc:
            self._collector.record_skip(
                ctx, element.action, reason=str(exc)
            )

        except WaitTimeoutError as exc:
            duration_ms = (time.monotonic() - start_ms) * 1000
            screenshot = self._take_screenshot(f"wait_timeout_{element.name}")
            phase = self._infer_failure_phase(exc)
            self._collector.record_fail(
                ctx, element.action, str(exc),
                failure_phase=phase,
                screenshot_path=screenshot,
                duration_ms=duration_ms,
            )

        except ElementActionError as exc:
            duration_ms = (time.monotonic() - start_ms) * 1000
            screenshot = self._take_screenshot(f"action_error_{element.name}")
            self._collector.record_fail(
                ctx, element.action, str(exc),
                failure_phase=FailurePhase.ACTION,
                screenshot_path=screenshot,
                duration_ms=duration_ms,
            )

        except Exception as exc:
            duration_ms = (time.monotonic() - start_ms) * 1000
            logger.exception("[Element] Unexpected error for '%s'", element.name)
            screenshot = self._take_screenshot(f"unexpected_error_{element.name}")
            self._collector.record_fail(
                ctx, element.action, f"Unexpected: {exc}",
                failure_phase=FailurePhase.ACTION,
                screenshot_path=screenshot,
                duration_ms=duration_ms,
            )

    def _run_validations(
        self,
        validations: Optional[List[AssertionDefinition]],
        ctx: ExecutionContext,
    ) -> None:
        """Run page/section-level validations after their elements finish.

        Each validation resolves through the exact same path as a
        per-element assertion (``ElementActions._assert``): build a
        ``WaitConditionDefinition`` from the ``AssertionDefinition`` fields
        and call ``WaitManager.wait_for_condition``. A failure is always
        recorded first (tagged ``FailurePhase.ASSERTION``); ``on_fail`` then
        decides whether to continue to the next validation/section/page
        (default) or raise ``WorkflowAbortSignal`` to stop the entire run.
        """
        if not validations:
            return

        for validation in validations:
            name = validation.name or self._synthesize_validation_name(validation)
            v_ctx = ctx.at_element(name)
            start_ms = time.monotonic()
            wait_def = WaitConditionDefinition(
                condition=validation.condition,
                timeout=validation.timeout,
                locator=validation.locator,
                text_expected=validation.text_expected,
                attribute_name=validation.attribute_name,
                attribute_value=validation.attribute_value,
            )

            try:
                self._wm.wait_for_condition(wait_def, element_name=name)
                duration_ms = (time.monotonic() - start_ms) * 1000
                self._collector.record_pass(v_ctx, ActionType.ASSERT_ONLY, duration_ms=duration_ms)

            except Exception as exc:
                duration_ms = (time.monotonic() - start_ms) * 1000
                screenshot = self._take_screenshot(f"validation_failed_{name}")
                self._collector.record_fail(
                    v_ctx, ActionType.ASSERT_ONLY, str(exc),
                    failure_phase=FailurePhase.ASSERTION,
                    screenshot_path=screenshot,
                    duration_ms=duration_ms,
                )
                if validation.on_fail == "abort":
                    raise WorkflowAbortSignal(name, str(exc)) from exc

    @staticmethod
    def _synthesize_validation_name(validation: AssertionDefinition) -> str:
        """Label a validation for StepResult reporting when ``name`` is unset."""
        if validation.locator:
            return f"{validation.condition.value}: {validation.locator.by}={validation.locator.value}"
        return validation.condition.value

    def _take_screenshot(self, name: str) -> Optional[str]:
        """Capture a screenshot, coercing the result to ``Optional[str]``.

        ``BasePage.take_screenshot`` returns a path string or ``None`` in production,
        which ``StepResult.screenshot_path`` accepts directly. This wrapper guards the
        failure branches so a non-str return (e.g. a mocked page in unit tests) becomes
        ``None`` rather than failing ``StepResult`` validation.
        """
        path = self._page.take_screenshot(name)
        return path if isinstance(path, str) else None

    @staticmethod
    def _infer_failure_phase(exc: WaitTimeoutError) -> FailurePhase:
        msg = str(exc).lower()
        # Match only explicit phase labels to avoid false positives from condition names
        # (e.g. "present" contains "pre", "post_something" could match "post").
        if "pre_wait" in msg:
            return FailurePhase.PRE_WAIT
        if "post_wait" in msg:
            return FailurePhase.POST_WAIT
        return FailurePhase.ACTION

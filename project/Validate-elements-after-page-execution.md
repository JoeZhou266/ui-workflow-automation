Implement a post-execution validation feature for pages and sections in the
Playwright workflow engine (`src/workflow/workflow_engine.py`).

Context (from CLAUDE.md / playwright-migrate.md / README.md):
- Hierarchy is Workflow → Tabs → Pages → Sections → Elements. `WorkflowEngine`
  traverses it in `_run_page()` / `_run_section()` / `_run_element()`.
- Elements already support a per-element `assertions: List[AssertionDefinition]`
  (src/models/workflow_models.py) that runs immediately after that one
  element's own action, via `ElementActions._run_assertions()`. It reuses
  `WaitConditionType` + `WaitManager.wait_for_condition()` — no new wait
  primitives, just resolve-and-wait against the existing Playwright
  `Locator`/`expect()` layer migrated in playwright-migrate.md.
- There is currently no equivalent at the **page** or **section** level: no
  way to say "once every element in this page/section has run, check that
  the page actually ended up in the state I expect" (e.g. a saved-record ID
  appeared, a success banner is visible, a row count matches, a field that
  several elements touched now holds the right value). `post_wait` on the
  last element is not the same thing — it blocks that one element's step
  only, is validated inline, and doesn't aggregate "the whole section/page
  is now correct" as its own reportable step.
- `FailurePhase` already defines an `ASSERTION` value (src/core/enums.py) but
  nothing currently sets it — today's per-element assertion failures surface
  as `FailurePhase.ACTION` because `_assert()` raises `ElementActionError`,
  which `WorkflowEngine._run_element`'s exception handling always tags
  `ACTION`. This new feature should finally give `FailurePhase.ASSERTION` a
  real meaning: distinguishing "an action failed" from "everything ran, but
  the end state is wrong."
- CLAUDE.md's own "Workflow execution sequence" section already says, of any
  failure: "record phase ... continue or abort per config" — but no `abort`
  path exists anywhere in `src/` today (confirmed by grep); every failure
  mode currently implemented is "record FAILED/SKIPPED and keep going."
  This feature is the first thing to actually implement the "abort" half of
  that sentence, scoped specifically to validation failures (not a
  general-purpose engine-wide abort for element action failures, which
  stays continue-only and out of scope here).

Goal:
After all elements in a `SectionDefinition` finish executing (section-level),
and after all sections in a `PageDefinition` finish executing (page-level),
run a declared list of validation checks against the current page state and
record each as its own pass/fail step — independent of, and in addition to,
the existing per-element `assertions` — with each validation able to choose
whether its own failure should merely be recorded (the default, matching
every other failure mode in the engine today) or should stop the entire
workflow run.

Requirements:

1. Add a `validations: Optional[List[AssertionDefinition]]` field to both
   `SectionDefinition` and `PageDefinition` in `src/models/workflow_models.py`
   — reuse the existing `AssertionDefinition` model as-is rather than
   introducing a parallel type; element-level `assertions` and page/section
   -level `validations` are then literally the same shape, just attached at
   a different point in the hierarchy.

   The one gap: `AssertionDefinition` has no `name`, which per-element
   `assertions` gets away with because `ElementActions._run_assertions()`
   already has the parent `element.name` to label the `StepResult` with.
   A page/section-level entry has no such parent. Rather than fork the
   model over one field, add `name: Optional[str] = None` directly to
   `AssertionDefinition` — fully additive and backward compatible (existing
   per-element `assertions` JSON needs no change; `name` stays unused there).
   When absent, synthesize a label for the `StepResult` from what's already
   on the definition, e.g. `f"{condition.value}: {locator.by}={locator.value}"`
   (or just `condition.value` when there's no locator, as with
   `url_contains`).

   Also add `on_fail: Literal["continue", "abort"] = "continue"` to
   `AssertionDefinition`, same additive/backward-compatible reasoning as
   `name`. `"continue"` is the default so existing per-element `assertions`
   JSON is unaffected and matches today's engine-wide behavior (every
   failure mode currently implemented just records FAILED and keeps going).
   `"abort"` only has teeth for page/section-level `validations` (see #5) —
   per-element `assertions` ignore it, since a single element's assertion
   stopping the whole workflow would be a much bigger behavior change than
   this feature is asking for.

2. Section-level validations run in `WorkflowEngine._run_section()` after its
   `for element in section.elements` loop completes (including after any
   `index_range` expansion from Phase 22) — not per element, once per
   section. Page-level validations run in `_run_page()` after its
   `for section in page.ordered_sections` loop completes.

3. Each validation reuses the exact same resolution path as today's
   per-element `assertions` in `ElementActions._assert()`: build a
   `WaitConditionDefinition` from the `AssertionDefinition` fields and call
   `WaitManager.wait_for_condition()` — no new Playwright-facing code, no
   new `WaitConditionType` values, no new resolution logic. `${param}`
   tokens in `locator.value` go through the existing non-anchored
   `resolve_locator_params()` (Phase 21); `text_expected`/`attribute_value`
   go through the existing anchored `resolve_dynamic_value()` (Phase 17) —
   same param set the page/section's elements already resolved against.

4. Record each validation as its own `StepResult` via `ResultCollector`,
   using `name` (or the synthesized fallback from #1) as `element_name` and
   a section/page name of `"<validations>"` (or similar sentinel) so report
   drill-downs can tell a validation step apart from a real element step at
   a glance. On failure, tag `failure_phase=FailurePhase.ASSERTION` (first
   real use of that value) and capture a screenshot the same way
   element-action failures do.

5. Failure philosophy: a failed validation is always recorded as FAILED
   first (step #4 happens regardless), then branches on its `on_fail`:

   - `"continue"` (default): matches every other failure mode in the engine
     today — execution proceeds to the next section/page/tab, consistent
     with how a failed element never stops its siblings, and how a
     `PageLoadError` skips only the rest of that one page's elements but
     lets the workflow continue to the next page.

   - `"abort"`: stops the *entire* workflow run, not just the current
     page/section — the intended use is a validation critical enough that
     nothing downstream is meaningful if it fails (e.g. a login confirmation
     never appeared, so every later page will fail anyway for the same
     root cause). Implement as a new `WorkflowAbortSignal` exception
     (`src/core/exceptions.py`, same shape as `SkipElementSignal` — a
     control-flow signal, not a real error) raised right after the FAILED
     `StepResult` is recorded. Let it propagate up through
     `_run_section()` → `_run_page()` → `_run_tab()`; catch it once in
     `WorkflowEngine.run()`, immediately after the `for tab in
     self._definition.ordered_tabs` loop would otherwise continue, so the
     remaining tabs/pages/sections are skipped but `self._collector.finish()`
     and `summary()` still run — the report reflects an aborted-but-complete
     run, not a crash. Remaining elements in the section/page that raised
     are also skipped, same as how a `PageLoadError` already short-circuits
     a page's own `for section in page.ordered_sections` loop.

6. No interaction with `skip_if_not_visible` — that's an element-dispatch
   concept (`ActionFactory`'s visibility probe); a page/section validation
   that can't find its target element is a genuine failure, not a skip,
   since the whole point is confirming the end state exists.

7. JSON shape (illustrative) — note `validations` entries are exactly
   `AssertionDefinition` objects, the same shape already accepted today
   under an element's `assertions` list, just with the new optional `name`
   and `on_fail`:
   ```json
   {
     "name": "Login Page",
     "order": 1,
     "sections": [ ... ],
     "validations": [
       {
         "name": "Login succeeded",
         "condition": "visible",
         "locator": { "by": "css_selector", "value": ".flash.success" },
         "timeout": 5,
         "on_fail": "abort"
       }
     ]
   }
   ```
   and a section-level example where a failure is informational rather than
   fatal, so it's left at the default:
   ```json
   {
     "name": "Checkboxes",
     "order": 1,
     "elements": [ ... ],
     "validations": [
       {
         "name": "Both checkboxes reflect final state",
         "condition": "selected",
         "locator": { "by": "css_selector", "value": "input[type='checkbox']:nth-of-type(1)" },
         "timeout": 5
       }
     ]
   }
   ```

8. Unit-test only (no new browser surface): mock `WaitManager` the same way
   `tests/unit/test_action_dispatch.py` and the engine-level tests already
   do — this is pure orchestration (model field + two new loop-tail calls +
   result recording), not a new interaction primitive, so it needs no new
   Playwright-facing code and no smoke-test fixture changes. Cover both
   `on_fail` branches explicitly at the engine level: a `"continue"`
   validation failure followed by proof that the next section/page/tab
   still ran, and an `"abort"` validation failure followed by proof that
   `run()` returned a `summary()` with `finish()` already called and that
   no further tabs/pages/elements were touched after the abort point.

9. `validations` entries must support `$ref` file references, same as
   `tabs`/`pages`/`sections` already do (see "Splitting workflows with
   `$ref` file references" in README.md). **Confirmed: this requires no
   resolver or loader changes at all.** `src/data/json_loader.py`'s
   `resolve_refs()` recurses generically over every dict/list in the raw
   JSON tree looking for a `$ref` key — it has no knowledge of "tabs" vs
   "pages" vs "validations" as distinct concepts, so a `{"$ref":
   "./validations/login_succeeded.json"}` entry inside a `validations`
   array resolves to the referenced `AssertionDefinition`-shaped JSON
   exactly like any other `$ref` node, entirely for free, before
   `WorkflowDefinition.model_validate()` ever runs.

   This was still worth locking down explicitly rather than leaving as an
   untested emergent property — a future change to `resolve_refs()` or the
   loader could silently break it without any existing test failing, since
   no prior test exercised `$ref` inside a `validations` list specifically.
   Covered by `tests/unit/test_json_loader.py::test_load_resolves_page_validations_ref`,
   `test_load_resolves_section_validations_ref`, and a real fixture pair
   (`testdata/workflows/nested_ref_validations_workflow.json` +
   `testdata/workflows/validations/login_succeeded.json`) exercised by
   `test_load_nested_ref_validations_fixture`.

---

**Status:** Implemented. All of requirements 1–9 above are in place:
`src/models/workflow_models.py` (`AssertionDefinition.name`/`on_fail`,
`SectionDefinition.validations`, `PageDefinition.validations`),
`src/core/exceptions.py` (`WorkflowAbortSignal`),
`src/workflow/workflow_engine.py` (`_run_validations`, wiring in
`_run_section`/`_run_page`, the single abort catch in `run()`), and the
`$ref`-in-`validations` fixtures/tests described in #9. README.md's
"Validating page/section state after execution" section documents the
feature for workflow authors.

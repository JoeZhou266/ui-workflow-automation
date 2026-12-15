# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project goal

Data-driven Playwright workflow automation framework in **Python 3.14.5**. Reads workflow definitions from JSON files and executes browser interactions across a hierarchy of: Workflow → Tabs → Pages → Sections → Elements.

## Commands

```bash
# Install dependencies
pip install -r requirements.txt

# Run all tests
pytest

# Run a single test file
pytest tests/test_workflow_runner.py -v

# Run smoke tests only
pytest tests/smoke/ -v

# Run unit tests only (no browser)
pytest tests/unit/ -v

# Run with a specific workflow JSON
pytest tests/smoke/test_sample_workflow.py --workflow testdata/workflows/sample_workflow.json

# Run headless
pytest --headless

# Run with environment config
pytest --env qa
```

## Stack

- **Python 3.14.5** — `from __future__ import annotations` retained in source files (harmless on 3.14)
- **playwright** (sync API) — browser automation; manages its own browser binaries via `playwright install`
- **pytest** — test runner with fixtures for driver lifecycle
- **pydantic v1 or v2** — JSON schema validation (check installed version before using v2 syntax)
- **PyYAML** — environment config files
- **python-dotenv** — local env vars

## Architecture

The framework uses a hybrid model: Page Objects for page navigation/readiness, Section Components for reusable UI areas, and a metadata-driven action engine for element interactions. JSON is runtime configuration — no hardcoded Python class per workflow.

### Layer responsibilities

| Layer | Location | Responsibility |
|---|---|---|
| Models | `src/models/` | Pydantic types for workflow JSON (`WorkflowDefinition`, `TabDefinition`, `PageDefinition`, `SectionDefinition`, `ElementDefinition`) |
| Data | `src/data/` | JSON loading and validation |
| Driver | `src/driver/` | Chrome/Edge/Firefox launch via Playwright, headless/headed, teardown; `ActivePage` proxy for window/tab focus switching |
| Locators | `src/locators/` | Maps JSON `by` strings → Playwright `Locator` objects, resolved against a `scope` (page or parent locator) |
| UI base | `src/ui/` | `BasePage` and `BaseComponent` with all Playwright interaction methods |
| Actions | `src/actions/` | Dispatches element actions based on `element.type` + `element.action` |
| Waits | `src/waits/` | Centralized wait layer (see below) |
| Workflow | `src/workflow/` | Orchestrates hierarchy traversal, result collection, screenshots |
| Core | `src/core/` | Config, constants, exceptions, logger, enums |

### Synchronization layer (`src/waits/`)

This is critical — the application under test is AJAX-heavy. All waits go through this layer:

- `wait_manager.py` — single entry point wrapping Playwright's `expect()` web-first assertions and `Locator.wait_for()`, logs what it waits for, raises typed timeout errors
- `expected_states.py` — `poll_until()` bounded-poll helper plus predicates for the conditions `expect()` doesn't cover natively (`count_greater_than`, `options_count_greater_than`, new-page-appeared for window/tab switching)
- `ajax_monitor.py` — JS-based readiness checks via `page.evaluate()` (`document.readyState`, jQuery idle if present); must fail gracefully if globals absent
- `page_readiness.py` — combines document ready + load_criteria + spinner/overlay absence

Never use `time.sleep()` as a synchronization strategy. Any fallback sleep must be isolated in one helper, configurable, logged at WARNING, and commented with the reason.

### Workflow execution sequence

```
load JSON → validate → open start_url
  for each tab (sorted by order):
    for each page (sorted by order):
      wait_for_page_ready(load_criteria)
      for each section (sorted by order):
        for each element (in order):
          execute pre_wait
          execute action
          execute post_wait
          record StepResult
```

On any failure: capture screenshot + page HTML, record phase (page_load / pre_wait / action / post_wait), continue or abort per config.

### Domain model key fields

**ElementDefinition** adds: `pre_wait`, `post_wait`, `retryable`, `retry_count`

**LoadCriteria** includes: `locator`, `condition`, `timeout`, `require_document_ready`, `require_ajax_idle`, `spinner_locator`, `overlay_locator`

**WaitConditionType** values: `visible`, `clickable`, `present`, `invisible`, `selected`, `url_contains`, `text_equals`, `text_contains`, `value_equals`, `attribute_contains`, `attribute_equals`, `count_greater_than`, `options_count_greater_than`, `document_ready`, `ajax_idle`, `spinner_gone`, `overlay_gone`, `enabled`, `wait_seconds`

### Locator `by` values supported

`id`, `name`, `class_name`, `css_selector`, `xpath`, `link_text`, `partial_link_text`, `tag_name`

## Key constraints

- Prefer `id`, `name`, `data-*`, or stable CSS selectors over XPath
- Re-resolve `Locator`s rather than caching them across AJAX re-renders or window/tab switches — Playwright re-queries the DOM on every action, so there is no stale-element handling to write
- `safe_click()`: scroll into view → click (Playwright's `click()` already waits for visible/stable/enabled/unobscured internally — no manual retry needed)
- `clear_and_type()`: `fill()` (clears + dispatches input/change events) → optional `press("Tab")` for blur-triggered change events
- `implicit_wait` config is accepted but inert (logs a warning if non-zero) — Playwright always auto-waits per action; use explicit waits exclusively
- Window/tab focus: every layer holding "the driver" actually holds an `ActivePage` proxy (`src/driver/active_page.py`) whose `.current` attribute is the live Playwright `Page`; switching focus reassigns `.current`, which every holder observes immediately since they share the same proxy instance
- Environment config (base URLs, credentials) must come from `configs/env.*.yaml` or `.env`, never hardcoded

## Test organization

```
tests/
  conftest.py          # driver fixture, config fixture, workflow fixture
  unit/                # no browser: JSON parsing, validation, locator resolution, action dispatch
  smoke/               # real browser flows against sample workflows
```

Pytest fixtures own the driver lifecycle (`scope="function"` by default). The `--env`, `--headless`, and `--workflow` options are registered in `conftest.py`.
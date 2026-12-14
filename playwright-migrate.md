# Migrating ui-workflow-automation from Selenium to Playwright

This framework is **not** a page-object test suite — it's a JSON-driven engine
(`WorkflowDefinition → Tabs → Pages → Sections → Elements`) that interprets
workflow files via a generic action dispatcher. Selenium is used only inside
the infrastructure layers (`driver/`, `locators/`, `ui/`, `waits/`). The
`actions/`, `workflow/`, `models/`, `data/` layers are already
framework-agnostic — they talk to `BasePage`/`WaitManager`, never to
`selenium` directly. That means the migration is narrow in scope but deep in
one place: get `BasePage`, `BaseComponent`, `LocatorResolver`, `WaitManager`,
`AjaxMonitor`, `PageReadinessChecker`, and `DriverFactory`/`DriverManager`
right, and everything above them (actions, workflow engine, JSON contract)
needs **no changes**.

## Goal for the JSON contract

`testdata/workflows/*.json` must keep working unmodified. The `by` locator
strategies (`id`, `name`, `class_name`, `css_selector`, `xpath`, `link_text`,
`partial_link_text`, `tag_name`) and every `WaitConditionType` value all have
Playwright equivalents (mapped below), so `LocatorDefinition.by` validation
and existing workflow files do not need to change.

---

## Step 1 — Current architecture (for reference during migration)

| File | Selenium surface used |
|---|---|
| `src/driver/driver_factory.py` | `webdriver.Chrome/Firefox/Edge`, `*Options`, `*Service`, `webdriver-manager` for driver binaries |
| `src/driver/driver_manager.py` | Context manager owning `WebDriver.quit()` |
| `src/locators/locator_resolver.py` | `selenium.webdriver.common.by.By` — maps JSON `by` string → `By` constant, returns `(By, value)` tuple |
| `src/ui/base_page.py` | `WebDriver`, `WebElement`, `ActionChains` (imported, unused), `Keys`, `Select`, `execute_script` (scroll), `StaleElementReferenceException`, `ElementClickInterceptedException` + `time.sleep(0.5)` retry fallback |
| `src/ui/base_component.py` | Scoped `WebElement.find_element`/`find_elements` under a root element |
| `src/waits/wait_manager.py` | `WebDriverWait`, `expected_conditions` (`EC`), raises `WaitTimeoutError` on Selenium's `TimeoutException` |
| `src/waits/expected_states.py` | Custom `ExpectedCondition` callables (`driver -> bool`) for text/value/attribute/count checks, each swallowing `StaleElementReferenceException` |
| `src/waits/ajax_monitor.py` | `driver.execute_script(JS_DOCUMENT_READY / JS_JQUERY_ACTIVE)` |
| `src/waits/page_readiness.py` | Combines document-ready + ajax-idle + spinner/overlay invisibility + a configured condition |
| `src/workflow/navigator.py` | `driver.get(url)` |
| `src/utils/screenshots.py` | `driver.save_screenshot(path)` |
| `src/actions/element_actions.py` | Calls only `BasePage` methods — already framework-agnostic except the upload path (`el.send_keys(path)`) |
| `src/core/config.py` / `configs/env.*.yaml` | `implicit_wait`, `page_load_timeout`, `window_width/height`, `browser` |
| `tests/conftest.py` | `driver` fixture wraps `DriverManager` |
| `requirements.txt` / `pyproject.toml` | `selenium`, `webdriver-manager` |

Things that **already behave the Playwright way** and need no redesign:
`actions/action_factory.py`, `actions/element_actions.py` (dispatch logic),
`workflow/workflow_engine.py`, `workflow/execution_context.py`,
`workflow/result_collector.py`, every Pydantic model in `models/`, and the
JSON loader/validator in `data/`.

### Not present in this codebase (confirmed by grep) — no migration needed
- No `ActionChains` usage beyond a dead import in `base_page.py` (drag/drop,
  hover chains aren't implemented) — safe to delete the import.
- No alert/dialog handling (`switch_to.alert`).
- No iframe handling (`switch_to.frame`).
- No multi-window/multi-tab browser control. **Important naming collision:**
  the JSON model's "Tab" (`TabDefinition`) is a logical workflow grouping,
  not a browser tab — nothing here maps to `context.new_page()` /
  `expect_page()`.
- No Selenium Grid / remote WebDriver.
- No CI config in-repo today (no `.github/workflows`) — nothing to update
  there, but add one if/when CI is introduced (`playwright install
  --with-deps`).

If any of those are added later, see the **Playwright equivalents** table
below for the mapping to use.

---

## Step 2 — Layer-by-layer migration plan

### `src/driver/` — replace WebDriver creation with Playwright `Browser`/`Page`

Playwright's unit of "the thing tests act on" is a `Page`, not a raw browser
handle — so where today `WorkflowEngine(driver: WebDriver, ...)` is threaded
through every layer, it becomes `WorkflowEngine(page: Page, ...)`.

- `DriverFactory.create(...)` → a factory that does:
  ```python
  playwright = sync_playwright().start()
  browser = playwright[engine_for(browser_name)].launch(headless=headless, channel=channel_for(browser_name))
  context = browser.new_context(viewport={"width": window_width, "height": window_height})
  context.set_default_timeout(explicit_wait_timeout * 1000)
  context.set_default_navigation_timeout(page_load_timeout * 1000)
  page = context.new_page()
  ```
  Browser name mapping: `chrome` → `playwright.chromium`, `channel="chrome"`
  (uses real installed Chrome, matching current behaviour) — or plain
  `chromium` if the bundled Chromium is acceptable instead; `firefox` →
  `playwright.firefox`; `edge` → `playwright.chromium`, `channel="msedge"`.
- `DriverManager` keeps its role as the context-manager owning lifecycle, but
  now owns `playwright`, `browser`, `context`, and `page`, tearing all four
  down in `stop()` (`page.close()`/`context.close()`/`browser.close()`/
  `playwright.stop()`), in that order.
- `implicit_wait` (currently forced to `0`) has no Playwright equivalent and
  isn't needed — Playwright always auto-waits per action, never polls
  blindly. Keep the config field for backward-compat with existing
  `env.*.yaml` files but log a one-time deprecation warning instead of using
  it. `page_load_timeout` → `context.set_default_navigation_timeout()`.
  `explicit_wait_timeout` → `context.set_default_timeout()`, which also
  becomes the default timeout for every `expect()` assertion and locator
  wait, so most of the current `timeout=None → default_timeout` plumbing in
  `WaitManager` still makes sense unchanged.
- `webdriver-manager` and driver binaries are no longer needed at all —
  `playwright install [chromium firefox] [--with-deps]` replaces them
  entirely; no per-browser `driver_path` argument is needed since Playwright
  manages its own browser binaries.

### `src/locators/locator_resolver.py` — `By` tuple → Playwright `Locator` factory

Selenium's model is "resolve to a `(By, value)` tuple, then call
`driver.find_element(*tuple)` every time you need the element." Playwright's
model is "build a lazy `Locator` once; every action re-queries the DOM
through it," which is strictly better for an AJAX-heavy app (it's what
currently requires the custom `retry_on_stale` / `StaleElementReferenceException`
handling to simulate).

Change `LocatorResolver.resolve(locator, scope)` to return a `Locator` built
from `scope` (a `Page` or another `Locator`, replacing `WebElement` root
scoping in `BaseComponent`):

| JSON `by` | Playwright call |
|---|---|
| `id` | `scope.locator(f'#{css_escape(value)}')` or `scope.locator(f'[id="{value}"]')` (safer — ids can contain characters invalid as a bare CSS id) |
| `name` | `scope.locator(f'[name="{value}"]')` |
| `class_name` | `scope.locator(f'.{value}')` |
| `css_selector` | `scope.locator(value)` |
| `xpath` | `scope.locator(f'xpath={value}')` |
| `link_text` | `scope.get_by_role("link", name=value, exact=True)` |
| `partial_link_text` | `scope.get_by_role("link", name=value, exact=False)` |
| `tag_name` | `scope.locator(value)` (tag names are valid CSS selectors as-is) |

`LocatorResolver.resolve()` no longer needs an `element_name` purely for
error messages about unresolved `By` values — invalid `by` strings are still
caught the same way (unchanged `by_must_be_known` validator in
`workflow_models.py`), so this layer actually shrinks.

### `src/ui/base_page.py` / `src/ui/base_component.py` — the biggest simplification

Replace `WebDriver` + `WebElement` with `Page` + `Locator` everywhere.
Concretely:

| Current method | Playwright replacement | Notes |
|---|---|---|
| `find()` / `find_all()` | `locator = LocatorResolver.resolve(locator_def, self._scope)`; `find_all` → iterate `locator.all()` | No explicit "wait for present" needed first; actions wait themselves |
| `is_visible()` | `locator.is_visible()` | Already non-waiting/best-effort, same semantics |
| `get_text()` | `locator.inner_text().strip()` | |
| `get_attribute()` | `locator.get_attribute(attr)` | |
| `click()` | `locator.click()` | Auto-waits for visible+stable+enabled+receives-events |
| `safe_click()` | `locator.scroll_into_view_if_needed(); locator.click()` | **Delete** the `ElementClickInterceptedException` + `time.sleep(0.5)` fallback entirely — Playwright's click already retries internally until the element is the one receiving the click, so the manual retry loop is dead code under Playwright, not a gap to port |
| `type_text()` | `locator.type(text)` or `locator.press_sequentially(text)` | Use only if keystroke-by-keystroke events matter; otherwise prefer `fill()` |
| `clear_and_type()` | `locator.fill(text)`, then `locator.press("Tab")` if `trigger_change_event` | `fill()` already clears and dispatches `input`/`change` events — the `Keys.CONTROL+"a"` / `Keys.DELETE` workaround is no longer needed |
| `select_dropdown()` | `locator.select_option(label=value)` / `value=value` / `index=int(value)` | Direct 1:1 mapping for `text`/`value`/`index` |
| `check()` | `locator.check()` | Already idempotent (no-ops if already checked) — drop the manual `is_selected()` guard |
| `uncheck()` | `locator.uncheck()` | Same — idempotent |
| `scroll_into_view()` | `locator.scroll_into_view_if_needed()` | Drop the custom `execute_script` call |
| `take_screenshot()` | `self._page.screenshot(path=...)` | Same return-path contract |
| `retry_on_stale()` | **Delete.** | Playwright locators re-query the DOM on every call; `StaleElementReferenceException` doesn't exist in Playwright. `DEFAULT_STALE_RETRY_COUNT` in `constants.py` becomes dead config. |

`BaseComponent`'s root-scoping (`find_in_root`/`find_all_in_root`) becomes
trivial: build the root once as `self._page.locator(...)` (or keep it lazy —
Playwright lets you chain `root_locator.locator(child_selector)` without ever
calling anything that can go stale), then resolve child locators relative to
it instead of relative to `self._driver`.

`_do_upload` in `element_actions.py` (`el.send_keys(path)` on a file input) →
`locator.set_input_files(path)`.

### `src/waits/` — reimplement on `expect()` / `Locator.wait_for()`, keep the layer

CLAUDE.md's mandate to centralize waits through one layer still applies and
still matters (this app is AJAX-heavy and jQuery-aware); Playwright doesn't
remove the need for `WaitManager`/`PageReadinessChecker`, it just changes
what they call internally. Keep `WaitManager.wait_for_condition()` as the
single entry point used by `ActionFactory` and `PageReadinessChecker` — just
swap `WebDriverWait`/`EC` internals for Playwright primitives:

| `WaitConditionType` | Current (Selenium `EC`/custom) | Playwright replacement |
|---|---|---|
| `visible` | `EC.visibility_of_element_located` | `expect(locator).to_be_visible(timeout=...)` |
| `clickable` | `EC.element_to_be_clickable` | No direct concept — `expect(locator).to_be_visible()` + `.to_be_enabled()`; actual click-blocking checks happen automatically inside `locator.click()` itself, so this condition becomes mostly a no-op pre-check |
| `present` | `EC.presence_of_element_located` | `locator.wait_for(state="attached")` |
| `invisible` | `EC.invisibility_of_element_located` | `expect(locator).to_be_hidden(timeout=...)` — passes for detached-or-hidden, matching today's best-effort spinner/overlay semantics |
| `selected` | `EC.element_located_to_be_selected` | `expect(locator).to_be_checked()` for checkbox/radio |
| `url_contains` | `EC.url_contains` | `page.wait_for_url(f"**{fragment}**", timeout=...)` |
| `text_equals` | custom `element_text_equals` | `expect(locator).to_have_text(text, timeout=...)` |
| `text_contains` | custom `element_text_contains` | `expect(locator).to_contain_text(text, timeout=...)` |
| `value_equals` | custom `element_value_equals` | `expect(locator).to_have_value(value, timeout=...)` |
| `attribute_equals` | custom `element_attribute_equals` | `expect(locator).to_have_attribute(name, value, timeout=...)` |
| `attribute_contains` | custom `element_attribute_contains` | `expect(locator).to_have_attribute(name, re.compile(re.escape(value)), timeout=...)` (Playwright's attribute assertion accepts a regex) |
| `count_greater_than` | custom `element_count_greater_than` | **No single-call equivalent** — `to_have_count()` is exact-match only. Implement a small bounded poll helper: `wait_until(lambda: locator.count() > minimum, timeout)`. This is the one spot where the custom polling style survives unchanged in spirit, just calling `locator.count()` instead of `len(driver.find_elements(...))` |
| `options_count_greater_than` | custom `options_count_greater_than` | Same bounded-poll helper against `locator.locator("option").count()` |
| `document_ready` | JS poll via `AjaxMonitor` | `page.wait_for_load_state("load", timeout=...)` — this is a direct built-in replacement for the custom `JS_DOCUMENT_READY` poll |
| `ajax_idle` | JS poll via `AjaxMonitor` (jQuery-aware) | **Keep custom.** Playwright's `wait_for_load_state("networkidle")` is explicitly discouraged by Playwright's own docs for apps with polling/websockets, and doesn't know about jQuery specifically. Reimplement `AjaxMonitor.is_jquery_idle()`/`ajax_idle_condition()` with `page.evaluate(JS_JQUERY_ACTIVE)` inside the same bounded-poll helper used for counts — logic unchanged, only the JS-execution call changes (`driver.execute_script` → `page.evaluate`) |
| `spinner_gone` / `overlay_gone` | custom `element_gone` (= `EC.invisibility_of_element_located`) | `expect(locator).to_be_hidden(timeout=...)` |
| `enabled` | custom `element_enabled` | `expect(locator).to_be_enabled(timeout=...)` (optionally `.to_be_visible()` too, matching the current `is_displayed() and is_enabled()` combo) |

So `WaitManager._dispatch()` keeps its exact same `if/elif` shape — only the
right-hand side of each branch changes. `WaitTimeoutError` should now wrap
`playwright.sync_api.TimeoutError` (raised by `expect()` and
`locator.wait_for()`) instead of Selenium's `TimeoutException`.

`PageReadinessChecker.wait_for_page_ready()` needs no structural change —
document-ready / ajax-idle / spinner / overlay / configured-condition order
stays identical, each sub-check just calls into the new `WaitManager`.

### `src/workflow/navigator.py`

`driver.get(url)` → `page.goto(url)`. URL-joining logic (`urljoin`) is
unchanged. Note Playwright's `page.goto()` already waits for the `load` event
by default (configurable via `wait_until=`), which is a nice-to-have overlap
with `require_document_ready` but doesn't replace it — `load_criteria` is
evaluated per JSON definition, independent of navigation, since not every
page transition in a workflow is a full `goto()` (many are triggered by
clicking within the SPA).

### Models / data / actions / workflow — no changes required

`src/models/workflow_models.py`, `src/models/element_models.py`,
`src/data/json_loader.py`, `src/data/validators.py`,
`src/actions/action_factory.py`, `src/actions/value_resolver.py`,
`src/workflow/workflow_engine.py`, `src/workflow/execution_context.py`,
`src/workflow/result_collector.py` reference `BasePage`/`WaitManager`
abstractions, never Selenium types directly — only the `driver: WebDriver`
type hints need updating to `page: Page` for accuracy (cosmetic, not
behavioural). Double check `src/models/element_models.py` and
`src/core/enums.py` for any stray `selenium` imports before declaring this
layer done — none were found during research, but re-grep after the driver
layer changes land.

### Dependencies

`requirements.txt` / `pyproject.toml`:
- Remove: `selenium`, `webdriver-manager`
- Add: `playwright`
- Keep as-is: `pytest`, `pydantic`, `PyYAML`, `python-dotenv`,
  `allure-pytest`, `pytest-html` — none of these are Selenium-specific
- Add a one-time setup step to docs/CI: `playwright install chromium firefox
  msedge` (or `--with-deps` on Linux CI runners) replacing the
  `webdriver-manager` auto-download step

### `tests/conftest.py`

- Keep the `--env` / `--headless` / `--workflow` / `--browser` CLI options
  unchanged — they're framework-agnostic.
- Replace the `driver` fixture's body (not necessarily its name, to avoid
  touching `tests/smoke/test_sample_workflow.py`'s fixture-arg name) to start
  Playwright and yield a `Page` from the new `DriverManager`:
  ```python
  @pytest.fixture(scope="function")
  def driver(app_config: AppConfig):
      from src.driver.driver_manager import DriverManager
      manager = DriverManager(app_config)
      page = manager.start()
      yield page
      manager.stop()
  ```
  This keeps `test_workflow_runs_without_crash(driver, workflow_definition,
  app_config)` and `WorkflowEngine(driver=driver, ...)` unchanged — only the
  object `driver` refers to changes type, from `WebDriver` to `Page`.
- Optional follow-up (separate from the core migration, worth a deliberate
  decision rather than doing it implicitly): adopt the `pytest-playwright`
  plugin's own `browser`/`context`/`page` fixtures and retire the custom
  `DriverFactory`/`DriverManager` in favor of `browser_type_launch_args` /
  `browser_context_args` fixture overrides driven by `AppConfig`. This buys
  built-in `--headed`/`--browser`/trace/video CLI flags for free, but means
  rewriting `tests/conftest.py`'s fixture wiring more substantially. Treat as
  a nice-to-have after the mechanical migration is verified green, not a
  blocker for it.

### Config files (`configs/env.*.yaml`, `.env`)

No schema changes needed. `browser`, `headless`, `window_width/height`,
`page_load_timeout`, `explicit_wait_timeout`, `ajax_idle_timeout`,
`poll_frequency_ms` all keep meaning (mapped above). `implicit_wait` becomes
inert (log a deprecation warning rather than failing if it's present and
non-zero in someone's YAML).

---

## Step 3 — Suggested execution order (small, reviewable commits)

1. Swap dependencies (`requirements.txt`/`pyproject.toml`), run
   `playwright install`.
2. `src/driver/driver_factory.py` + `driver_manager.py` → Playwright
   `Browser`/`Context`/`Page` lifecycle. Nothing above this layer compiles
   yet — expected, fix forward.
3. `src/locators/locator_resolver.py` → returns `Locator`, not `(By, value)`.
4. `src/waits/ajax_monitor.py`, `expected_states.py`, `wait_manager.py`,
   `page_readiness.py` → table above. This is the largest single chunk;
   consider doing it as one commit since the pieces are interdependent.
5. `src/ui/base_page.py`, `src/ui/base_component.py` → `Page`/`Locator`
   throughout; delete `retry_on_stale`, the `ElementClickInterceptedException`
   retry-with-sleep, and the `ActionChains` import.
6. `src/ui/pages/dynamic_page.py`, `src/ui/sections/dynamic_section.py`,
   `src/workflow/navigator.py`, `src/utils/screenshots.py` — mechanical
   `driver` → `page` renames, `driver.get` → `page.goto`,
   `save_screenshot` → `page.screenshot(path=...)`.
7. `src/actions/element_actions.py`'s `_do_upload` →
   `locator.set_input_files(...)`. Everything else in `actions/` and
   `workflow/` should need no edits beyond type hints.
8. `tests/conftest.py` fixture body.
9. `README.md` — update the Requirements/Installation/Project Structure
   sections (currently describe Selenium/webdriver-manager explicitly).

Report what changed after each numbered step, per your own working style —
don't batch all 9 into one diff.

---

## Step 4 — Verify

- `pytest tests/unit -v` — these have no browser dependency; should be
  unaffected except for any Selenium-type imports leaking into
  `tests/unit/test_action_dispatch.py`, `test_locator_resolver.py`, etc. —
  check and update their assertions if they assert on `By` tuples or
  `WebElement`-shaped mocks.
- `pytest tests/smoke -v --workflow testdata/workflows/sample_workflow.json
  --headless` and again with `testdata/workflows/onboarding_workflow.json` —
  these are the real behavioural check, since they exercise every
  `ElementType`/`ActionType`/`WaitConditionType` combination currently
  defined in the sample JSON (text input, click with `post_wait`, checkbox
  check/uncheck, select-by-text dropdown, etc.).
- `grep -rn selenium --include=*.py src tests` and `grep -rn selenium
  requirements.txt pyproject.toml` — confirm zero remaining references.
- Confirm `summary.failed == 0` in the smoke test assertion still passes with
  identical pass/fail semantics to the Selenium run — the assertion itself
  (`tests/smoke/test_sample_workflow.py`) does not need to change.

## Known gaps to flag explicitly, not silently paper over

- `count_greater_than` / `options_count_greater_than` have no native
  Playwright assertion — they need the custom bounded-poll helper described
  above. Don't reach for `to_have_count()` thinking it's equivalent; it
  isn't (exact match only).
- `ajax_idle` must stay a custom jQuery-aware poll via `page.evaluate` —
  don't substitute `wait_for_load_state("networkidle")`, it's a different
  (and, per Playwright's own guidance, less reliable) signal for an
  AJAX-heavy app.
- `clickable` as a standalone pre-check loses its Selenium meaning since
  Playwright's click already does the equivalent work atomically; don't try
  to hand-roll a "clickable" probe that duplicates what `locator.click()`
  already guarantees — treat `visible` + `enabled` as the closest composable
  approximation if a `pre_wait`/`post_wait`/`assertion` JSON entry needs it
  before some non-click action.

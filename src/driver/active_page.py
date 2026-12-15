from __future__ import annotations

from typing import Any

from playwright.sync_api import Page


class ActivePage:
    """Mutable handle to the Playwright ``Page`` currently in focus.

    Selenium's ``WebDriver`` is a thin client to one remote session, so
    ``driver.switch_to.window(handle)`` mutates server-side session state —
    every Python object holding a reference to the same ``WebDriver``
    automatically operates against whichever window is now focused, with no
    extra plumbing. Playwright has no such shared session: each ``Page`` is a
    fixed handle to one tab, and there is nothing to "switch" server-side.

    This proxy restores the Selenium-like ergonomics the rest of the
    framework relies on (``BasePage``, ``WaitManager``, ``Navigator``, ...
    all hold one ``driver`` reference for the whole run): every layer holds
    *this* object instead of a raw ``Page``, and all attribute access
    forwards to whichever ``Page`` is current. Switching focus is just
    ``active_page.current = new_page`` — every holder sees it immediately
    since they all share this one proxy instance, not a copy of the page.
    """

    def __init__(self, page: Page) -> None:
        self.current = page

    def __getattr__(self, name: str) -> Any:
        return getattr(self.current, name)

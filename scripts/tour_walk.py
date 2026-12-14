# /// script
# requires-python = ">=3.11"
# dependencies = ["playwright", "click", "loguru"]
# ///
"""Play the whole guided tour in a headless browser, the way a visitor would.

The node test (tests/js/tour.test.mjs) only proves the selectors still exist; this
proves the tour still works: every step is reached with real mouse clicks, the
hands-on step (CIM-10 radio) really needs its click before Next ungreys, the page
is back to its arrival state at the end, and no console error fired on the way.
It also checks when the tour starts by itself: on a first visit to "/", never on a
shared search link (?q=...), never with ?tour=0, and not again once finished.

It needs the site and its search API served together, for example by
scripts/dev_server.py (or any server that maps /api/ to server/search.py):

    uv run scripts/tour_walk.py --base http://127.0.0.1:8474

Browser: the newest Playwright "chromium headless shell" found under
~/.cache/ms-playwright, else Playwright's default (run `uvx playwright install
chromium-headless-shell` once if neither exists).

Run after any change to the landing page, the header or the footer (CLAUDE.md).

Written by Claude Code (Opus 5.5).
"""

import sys
from pathlib import Path

import click
from loguru import logger
from playwright.sync_api import Page, sync_playwright

TAP = '#search-form .vpick input[value="cim10"]'


def headless_shell() -> str | None:
    """Path of the newest installed chromium headless shell, or None."""
    found = sorted(Path.home().glob(".cache/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-linux64/chrome-headless-shell"))
    return str(found[-1]) if found else None


# Every string handed to page.evaluate / wait_for_function is a function
# ("() => ..."): Playwright runs a bare expression through eval(), which the
# site's CSP (script-src 'self', no 'unsafe-eval') refuses once served the
# production way by scripts/dev_server.py.
def auto_started(*, page: Page, url: str) -> bool:
    """Open `url` in a fresh state and say whether the tour came up by itself."""
    page.goto(url)
    page.wait_for_timeout(600)
    return page.evaluate("() => Boolean(document.getElementById('tour-root') && !document.getElementById('tour-root').hidden)")


def walk(*, page: Page, base: str) -> list[str]:
    """Play every step from /?tour=1 and return the problems found (empty = fine)."""
    problems = []
    page.goto(f"{base}/?tour=1")
    if "tour=" in page.url:
        problems.append(f"?tour=1 was left in the URL: {page.url}")
    bubble = page.locator("#tour-root .tour-bubble")
    bubble.wait_for(state="visible", timeout=5000)
    total = int(page.locator("#tour-root .tour-step").inner_text().split("/")[1])
    for n in range(1, total + 1):
        counter = page.locator("#tour-root .tour-step").inner_text().replace(" ", "")
        if counter != f"{n}/{total}":
            problems.append(f"expected step {n}/{total}, the bubble says {counter}")
            break
        nxt = page.locator("#tour-root .tour-next")
        logger.info(f"step {n}/{total}: {page.locator('#tour-root .tour-body').inner_text()[:70]}")
        if nxt.is_disabled():
            # The hands-on step: Next stays grey until the real click, which advances.
            page.click(TAP)
            page.wait_for_function(f"() => document.querySelector('#tour-root .tour-step').textContent.replace(/ /g, '') !== '{n}/{total}'", timeout=5000)
            if "v=cim10" not in page.url:
                problems.append(f"step {n}: clicking CIM-10 did not switch the search: {page.url}")
            continue
        if n == 3 and page.locator("#results > li").count() == 0:
            problems.append("step 3: the demo search showed no results")
        page.wait_for_timeout(250)
        nxt.click()
        page.wait_for_timeout(400)
    page.wait_for_timeout(300)
    state = page.evaluate("""() => ({
        hidden: document.getElementById('tour-root').hidden,
        active: window.__TOUR_ACTIVE__,
        url: location.pathname + location.search,
        q: document.getElementById('q').value,
        results: document.querySelectorAll('#results > li').length,
        seen: localStorage.getItem('cim_tour_seen'),
    })""")
    expected = {"hidden": True, "active": False, "url": "/", "q": "", "results": 0, "seen": '"1"'}
    for key, want in expected.items():
        if state[key] != want:
            problems.append(f"end state: {key} is {state[key]!r}, expected {want!r}")
    return problems


@click.command()
@click.option("--base", default="http://127.0.0.1:8474", show_default=True, help="Where the site and its /api/ are served.")
def main(base: str) -> None:
    """Walk the guided tour headless and exit 1 on any problem."""
    base = base.rstrip("/")
    problems: list[str] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=headless_shell())
        for url, want in [(f"{base}/", True), (f"{base}/?q=asthme", False), (f"{base}/?tour=0", False)]:
            ctx = browser.new_context()
            started = auto_started(page=ctx.new_page(), url=url)
            if started != want:
                problems.append(f"{url}: the tour {'started' if started else 'did not start'} by itself")
            ctx.close()

        ctx = browser.new_context()
        page = ctx.new_page()
        errors: list[str] = []
        page.on("console", lambda m: m.type == "error" and errors.append(m.text))
        page.on("pageerror", lambda e: errors.append(str(e)))
        problems += walk(page=page, base=base)
        if auto_started(page=page, url=f"{base}/"):
            problems.append("the tour started again after it was finished")
        problems += [f"console: {e}" for e in errors]
        browser.close()

    for problem in problems:
        logger.error(problem)
    if problems:
        sys.exit(1)
    logger.success("tour walk: every step reached, clean end state, no console error")


if __name__ == "__main__":
    main()

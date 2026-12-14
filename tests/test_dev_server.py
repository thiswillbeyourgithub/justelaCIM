"""Tests for scripts/dev_server.py: it reads the real docker/Caddyfile and answers
the same table the docker probe checked against Caddy itself.

The table (path, client -> file served, type, twin advertised) is the contract of
the Markdown layer: browsers get HTML with a Link to the twin, agents get the twin,
`/` has the site guide as its twin, a missing page is 404.html for a browser and a
Markdown note for an agent.

Written by Claude Code (Opus 5.5).
"""

from pathlib import Path

import pytest
from dev_server import MARKDOWN, read_rules, resolve

BROWSER = {"accept": "text/html,*/*", "user_agent": "Mozilla/5.0 (X11; Linux x86_64)"}
CURL = {"accept": "*/*", "user_agent": "curl/8.5.0"}
ACCEPT_MD = {"accept": "text/markdown", "user_agent": "Mozilla/5.0"}


@pytest.fixture(scope="module")
def rules():
    return read_rules()


@pytest.fixture
def root(tmp_path: Path) -> Path:
    for rel in ("index.html", "404.html", "llms.txt", "about.html",
                "cim10/F32.1.html", "cim10/F32.1.md", "cim10/index.html", "cim10/index.md"):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(rel)
    return tmp_path.resolve()


@pytest.mark.parametrize(("target", "client", "served", "markdown", "twin"), [
    ("/", BROWSER, "index.html", False, "/llms.txt"),
    ("/cim10/F32.1", BROWSER, "cim10/F32.1.html", False, "/cim10/F32.1.md"),
    ("/cim10/", BROWSER, "cim10/index.html", False, "/cim10/index.md"),
    ("/about", BROWSER, "about.html", False, None),
    ("/cim10/F32.1.md", BROWSER, "cim10/F32.1.md", True, None),
    ("/cim10/F32.1", ACCEPT_MD, "cim10/F32.1.md", True, "/cim10/F32.1.md"),
    ("/cim10/", CURL, "cim10/index.md", True, "/cim10/index.md"),
    ("/", CURL, "llms.txt", True, "/llms.txt"),
    ("/about", CURL, "about.html", False, None),
    ("/.well-known/llms.txt", BROWSER, "llms.txt", False, None),
])
def test_pages_and_twins(rules, root: Path, target: str, client: dict, served: str,
                         markdown: bool, twin: str | None) -> None:
    answer = resolve(rules=rules, root=root, target=target, host="x", **client)
    assert answer.status == 200
    assert answer.file == root / served
    assert (answer.content_type == MARKDOWN) is markdown
    assert (answer.headers.get("X-Robots-Tag") == "noindex") is markdown
    link = answer.headers.get("Link")
    # Absolute, so /cim10/F32.1 does not resolve it to /cim10/cim10/F32.1.md.
    assert link == (f'<{twin}>; rel="alternate"; type="text/markdown"' if twin else None)


def test_missing_page_is_the_404_page_for_a_browser(rules, root: Path) -> None:
    answer = resolve(rules=rules, root=root, target="/cim10/NOPE", host="x", **BROWSER)
    assert (answer.status, answer.file) == (404, root / "404.html")


def test_missing_page_is_a_markdown_note_for_an_agent(rules, root: Path) -> None:
    answer = resolve(rules=rules, root=root, target="/cim10/NOPE", host="cim.example", **CURL)
    assert answer.status == 404 and answer.content_type == MARKDOWN
    body = answer.body.decode()
    assert body.startswith("# 404") and "https://cim.example/llms.txt" in body
    assert "{host}" not in body and not body.startswith(" ")


def test_only_the_search_routes_reach_the_upstream(rules, root: Path) -> None:
    for target in ("/api/search?q=x&v=cim10", "/api/search.md?q=x"):
        assert resolve(rules=rules, root=root, target=target, host="x", **BROWSER).upstream == "search:8653"
    hidden = resolve(rules=rules, root=root, target="/api/health", host="x", **BROWSER)
    assert hidden.upstream is None and hidden.status == 404


def test_headers_come_from_the_caddyfile(rules, root: Path) -> None:
    plain = resolve(rules=rules, root=root, target="/", host="x", **BROWSER).headers
    debug = resolve(rules=rules, root=root, target="/?debug=1", host="x", **BROWSER).headers
    csp = plain["Content-Security-Policy"]
    assert "default-src 'self'" in csp and "unsafe-inline" not in csp
    assert "{$" not in csp
    assert "style-src 'self' 'unsafe-inline'" in debug["Content-Security-Policy"]
    assert plain["Cache-Control"] == "no-cache"


def test_no_path_escapes_the_root(rules, root: Path) -> None:
    (root.parent / "secret.html").write_text("no")
    answer = resolve(rules=rules, root=root, target="/../secret", host="x", **BROWSER)
    assert answer.status == 404

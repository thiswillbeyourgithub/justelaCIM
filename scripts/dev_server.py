# /// script
# requires-python = ">=3.11"
# dependencies = ["click", "loguru"]
# ///
"""Serve `dist/www/` locally the way production Caddy does, search included.

The site is static apart from `/api/search` and `/api/search.md`, which Caddy
proxies to server/search.py. Opening `dist/www/index.html` from disk gives a page
that cannot search, and `python -m http.server` gets the URL scheme wrong: code
pages are stored as `cim10/F32.1.html` and linked as `/cim10/F32.1`.

This script is the Caddy part and nothing more. It ranks and embeds nothing: the
upstream is the real service against the real index, run locally as

    INDEX_DIR=$PWD/dist/index EMBED_URL=http://127.0.0.1:8461 uv run server/search.py

with justelesRCP's encoder (or anything speaking its wire format) on 8461. So
what the browser shows comes from the same ranker and index as on the VPS.

**What it mimics is read out of `docker/Caddyfile`** rather than restated here, so
the two cannot drift silently:

* the proxied paths and their upstream (`@search path ...` + `reverse_proxy`);
* the security headers, the Content-Security-Policy among them, and the
  find/replace edits `?debug=1` makes to them. A local server without the CSP
  hides a whole class of production-only breakage (a `style=""` attribute is
  blocked by `style-src 'self'`, quietly);
* who counts as an agent (the `@agent` Accept and User-Agent regexes), the guessed
  addresses of the guide (`@llms_alias`) and the Markdown 404 note.

The resolution order itself (twin, alias, negotiation, try_files, 404) is code in
`resolve()`, written after the Caddyfile's directives; tests/test_dev_server.py
plays the same table as the docker probe against both.

Deliberate differences, because copying them would only hide mistakes:

* No rate limit and no compression. Both are Caddy's, checked against the real
  Caddyfile in a container.
* `/app-config.js` is the placeholder copied from `web/` (production renders it
  from the environment). Empty means "off" for every key, so the local site
  tracks nothing and shows no DEV popup.

Usage: uv run scripts/dev_server.py [--port 8474] [--upstream http://127.0.0.1:8653]

Written by Claude Code (Opus 5.5).
"""

from __future__ import annotations

import http.server
import re
import socketserver
import sys
import textwrap
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

import click
from loguru import logger

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lib.common import DIST, ROOT  # noqa: E402

CADDYFILE = ROOT / "docker" / "Caddyfile"
MARKDOWN = "text/markdown; charset=utf-8"
# The types file_server would send for what the site ships. Python's table has no
# .md and, on some systems, no .webmanifest; an explicit map keeps local and
# production answers identical whatever the host's /etc/mime.types says.
TYPES = {
    ".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8", ".mjs": "text/javascript; charset=utf-8",
    ".json": "application/json", ".txt": "text/plain; charset=utf-8",
    ".xml": "text/xml; charset=utf-8", ".svg": "image/svg+xml", ".png": "image/png",
    ".webmanifest": "application/manifest+json", ".woff2": "font/woff2", ".md": MARKDOWN,
}


@dataclass
class Rules:
    """What `docker/Caddyfile` says, in the shape `resolve()` needs.

    Attributes
    ----------
    proxied
        Path -> upstream host:port, e.g. `{"/api/search": "search:8653"}`.
    headers
        The `(security_headers)` block, placeholders resolved to their defaults,
        e.g. `{"Cache-Control": "no-cache", "Content-Security-Policy": "...", ...}`.
    debug_edits
        `(header, find, replace)` applied on `?debug=1`.
    agent_accept, agent_ua
        The two halves of the `@agent` expression, as compiled regexes.
    llms_aliases
        The `@llms_alias` paths rewritten to `/llms.txt`.
    not_found_md
        The agent 404 note, `{host}` left in for the caller to fill.
    """

    proxied: dict[str, str]
    headers: dict[str, str]
    debug_edits: list[tuple[str, str, str]]
    agent_accept: re.Pattern
    agent_ua: re.Pattern
    llms_aliases: set[str]
    not_found_md: str


def _strip_comments(text: str) -> str:
    """Drop whole-line `#` comments, so a path named in a comment is not a rule."""
    return re.sub(r"(?m)^\s*#.*$", "", text)


def _block(text: str, opener: str) -> str:
    """The body of the `{ ... }` block opened by the first line matching `opener`.

    Brace counting, so nested blocks stay inside. Raises ValueError when absent,
    because a rule silently missing locally is exactly the drift this file avoids.
    """
    match = re.search(opener + r"\s*\{", text)
    if not match:
        raise ValueError(f"no block {opener!r} in the Caddyfile")
    depth, i = 1, match.end()
    while depth:
        depth += {"{": 1, "}": -1}.get(text[i], 0)
        i += 1
    return text[match.end():i - 1]


def read_rules(caddyfile: Path = CADDYFILE) -> Rules:
    """Parse the parts of the Caddyfile this server mimics.

    Parameters
    ----------
    caddyfile
        Path to `docker/Caddyfile`.

    Returns
    -------
    Rules
        See the class. Every field is required: a ValueError names the first one
        missing, so a renamed matcher stops the dev server instead of quietly
        serving something production does not.
    """
    raw = caddyfile.read_text(encoding="utf-8")
    text = _strip_comments(raw)
    header_body = _block(_block(text, r"\(security_headers\)"), r"\bheader")
    headers = {name: re.sub(r"\{\$[A-Z_]+:([^}]*)\}", r"\1", value)
               for name, value in re.findall(r'(?m)^\s*([A-Za-z-]+)\s+"([^"]*)"\s*$', header_body)}
    debug_edits = re.findall(r'(?m)^\s*([A-Za-z-]+)\s+"([^"]*)"\s+"([^"]*)"\s*$',
                             _block(text, r"header @debug"))
    proxied: dict[str, str] = {}
    for name, paths in re.findall(r"(?m)^\s*@(\w+)\s+path\s+(.+)$", text):
        upstream = re.search(r"reverse_proxy\s+(\S+)", _block(text, rf"handle @{name}")) \
            if re.search(rf"handle @{name}\s*\{{", text) else None
        if upstream:
            proxied.update({p: upstream.group(1) for p in paths.split()})
    aliases = re.search(r"(?m)^\s*@llms_alias\s+path\s+(.+)$", text)
    accept = re.search(r"header_regexp\('Accept',\s*'([^']+)'\)", text)
    ua = re.search(r"header_regexp\('User-Agent',\s*'([^']+)'\)", text)
    # The heredoc keeps its indentation in the file; Caddy strips the closing
    # marker's indentation from every line, which dedent reproduces.
    note = re.search(r"respond <<MD\n(.*?)\n\s*MD 404", raw, re.S)
    missing = [what for what, got in (("proxied paths", proxied), ("headers", headers),
                                      ("debug edits", debug_edits), ("@llms_alias", aliases),
                                      ("@agent Accept", accept), ("@agent User-Agent", ua),
                                      ("Markdown 404", note)) if not got]
    if missing:
        raise ValueError(f"{caddyfile}: cannot find {', '.join(missing)}")
    return Rules(proxied=proxied, headers=headers, debug_edits=debug_edits,
                 agent_accept=re.compile(accept.group(1)), agent_ua=re.compile(ua.group(1)),
                 llms_aliases=set(aliases.group(1).split()),
                 not_found_md=textwrap.dedent(note.group(1)) + "\n")


@dataclass
class Answer:
    """What to send for one request.

    Exactly one of `file` (a path under the root), `body` (generated bytes) or
    `upstream` (forward to host:port) is set.
    """

    status: int = 200
    file: Path | None = None
    body: bytes | None = None
    upstream: str | None = None
    content_type: str | None = None
    headers: dict[str, str] = field(default_factory=dict)


def resolve(*, rules: Rules, root: Path, target: str, accept: str, user_agent: str,
            host: str) -> Answer:
    """Decide the answer to a GET the way the Caddyfile's directives do.

    Parameters
    ----------
    rules
        From `read_rules()`.
    root
        The served tree (`dist/www`).
    target
        The request target, query string included (`/cim10/F32.1?debug=1`).
    accept, user_agent, host
        The request headers that matter.

    Returns
    -------
    Answer
        For example, with the real Caddyfile and a built site:
        `/cim10/F32.1` from a browser is `cim10/F32.1.html` with
        `Link: </cim10/F32.1.md>; rel="alternate"; type="text/markdown"`, and the
        same URL with `Accept: text/markdown` is `cim10/F32.1.md` as text/markdown
        with `X-Robots-Tag: noindex`.
    """
    split = urllib.parse.urlsplit(target)
    path = urllib.parse.unquote(split.path)
    headers = dict(rules.headers)
    if "1" in urllib.parse.parse_qs(split.query).get("debug", []):
        for name, find, replace in rules.debug_edits:
            if name in headers:
                headers[name] = headers[name].replace(find, replace)
    if path in rules.proxied:
        return Answer(upstream=rules.proxied[path], headers=headers)
    if path.startswith("/api/"):
        return Answer(status=404, body=b"", headers=headers)

    def exists(rel: str) -> Path | None:
        """The file at `rel` under root, refusing anything that escapes it."""
        found = (root / rel.lstrip("/")).resolve()
        return found if found.is_file() and root in found.parents else None

    # The twin, read before any rewrite, like the Caddyfile's `vars`.
    twin = None
    if path in ("/", "/index.html"):
        twin = "/llms.txt"
    elif exists(f"{path}.md"):
        twin = f"{path}.md"
    elif path.endswith("/") and exists(f"{path}index.md"):
        twin = f"{path}index.md"
    agent = bool(rules.agent_accept.search(accept) or rules.agent_ua.search(user_agent))
    if twin:
        headers["Link"] = f'<{twin}>; rel="alternate"; type="text/markdown"'
        headers["Vary"] = "Accept, User-Agent"
    served = path
    content_type = None
    if path in rules.llms_aliases:
        served = "/llms.txt"
    elif agent and twin:
        served, content_type = twin, MARKDOWN
        headers["X-Robots-Tag"] = "noindex"
    if path.endswith(".md"):
        content_type = MARKDOWN
        headers["X-Robots-Tag"] = "noindex"
    # try_files {path} {path}.html {path}/index.html
    for candidate in (served, f"{served}.html", f"{served.rstrip('/')}/index.html"):
        found = exists(candidate)
        if found:
            return Answer(file=found, content_type=content_type, headers=headers)
    # handle_errors 404: a fresh header set (security_headers only).
    headers = dict(rules.headers)
    if agent:
        return Answer(status=404, body=rules.not_found_md.replace("{host}", host).encode(),
                      content_type=MARKDOWN, headers=headers)
    return Answer(status=404, file=exists("/404.html"), headers=headers)


class Handler(http.server.BaseHTTPRequestHandler):
    """GET only, like the site: the search is a GET with the query in the URL."""

    rules: Rules
    root: Path
    upstream: str = "http://127.0.0.1:8653"
    timeout: float = 30.0

    def do_GET(self) -> None:  # noqa: N802 (http.server's naming)
        """Answer from `resolve()`: a file, a generated body, or the upstream's answer."""
        answer = resolve(rules=self.rules, root=self.root, target=self.path,
                         accept=self.headers.get("Accept", ""),
                         user_agent=self.headers.get("User-Agent", ""),
                         host=self.headers.get("Host", "localhost"))
        if answer.upstream:
            self._forward(answer)
            return
        if answer.file is not None:
            payload = answer.file.read_bytes()
            content_type = answer.content_type or TYPES.get(answer.file.suffix, "application/octet-stream")
        else:
            payload = answer.body or b""
            content_type = answer.content_type or "text/plain; charset=utf-8"
        self._send(status=answer.status, payload=payload, content_type=content_type,
                   headers=answer.headers)

    def _forward(self, answer: Answer) -> None:
        """Pass the request to the search service and copy its answer back.

        The production upstream name (`search:8653`) only resolves inside compose,
        so the local `--upstream` base URL replaces it. Down is answered 502, as
        Caddy would, which the page turns into its "search unavailable" message.
        """
        request = urllib.request.Request(f"{self.upstream}{self.path}",
                                         headers={"Host": self.headers.get("Host", "")})
        extra = dict(answer.headers)
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as reply:
                payload, status, got = reply.read(), reply.status, reply.headers
        except urllib.error.HTTPError as exc:
            payload, status, got = exc.read(), exc.code, exc.headers
        except OSError as exc:
            # The search text is in self.path: log the path only, as production does.
            logger.error(f"upstream {self.upstream} unreachable for "
                         f"{urllib.parse.urlsplit(self.path).path}: {exc}")
            self._send(status=502, payload=b"", content_type="text/plain; charset=utf-8",
                       headers=extra)
            return
        if got.get("Retry-After"):
            extra["Retry-After"] = got["Retry-After"]
        self._send(status=status, payload=payload,
                   content_type=got.get("Content-Type", "application/json"), headers=extra)

    def _send(self, *, status: int, payload: bytes, content_type: str,
              headers: dict[str, str]) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        for name, value in headers.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, fmt: str, *args) -> None:
        # Without the query string: ?q= is what a visitor looked up.
        logger.debug(re.sub(r"\?\S*", "", fmt % args))


class Server(socketserver.ThreadingTCPServer):
    """Threaded: a search waiting on the encoder must not stall the page's assets."""

    daemon_threads = True
    allow_reuse_address = True


@click.command()
@click.option("--root", type=click.Path(exists=True, file_okay=False, path_type=Path),
              default=DIST / "www", show_default=True, help="The built site (scripts/build_site.py).")
@click.option("--port", type=int, default=8474, show_default=True,
              help="Local port (scripts/tour_walk.py expects 8474). Not 8654, the container's.")
@click.option("--host", default="127.0.0.1", show_default=True, help="Bind address.")
@click.option("--upstream", default="http://127.0.0.1:8653", show_default=True,
              help="The search service, server/search.py, run locally against dist/index.")
@click.option("--caddyfile", type=click.Path(exists=True, dir_okay=False, path_type=Path),
              default=CADDYFILE, show_default=True, help="Where the rules are read from.")
def main(root: Path, port: int, host: str, upstream: str, caddyfile: Path) -> None:
    """Serve the built site with the Caddyfile's rules and the search proxied."""
    try:
        Handler.rules = read_rules(caddyfile)
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc
    Handler.root = root.resolve()
    Handler.upstream = upstream.rstrip("/")
    logger.info(f"rules from {caddyfile}: proxied {sorted(Handler.rules.proxied)}, "
                f"{len(Handler.rules.headers)} headers (CSP included)")
    with Server((host, port), Handler) as server:
        logger.success(f"serving {root} on http://{host}:{port} (search -> {Handler.upstream})")
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            logger.info("stopped")


if __name__ == "__main__":
    main()

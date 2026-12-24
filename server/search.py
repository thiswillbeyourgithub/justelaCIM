#!/usr/bin/env python
# /// script
# requires-python = ">=3.11"
# dependencies = ["numpy", "snowballstemmer"]
# ///
"""The search service: one query in, ranked CIM-10 or CIM-11 codes out.

Standard library HTTP plus numpy and snowballstemmer (pure Python, for the BM25
stems), nothing else, so its container stays small and read-only. It loads
`dist/index/<v>/` (written by `scripts/build_index.py`) at start and never writes
anything.

Routes (all GET):

- `/api/search?q=...&v=cim10|cim11&n=20&title_only=1|0` (v defaults to cim10,
  title_only to 1: only title rows match; pass title_only=0 to also match
  synonyms, inclusions, definitions and exclusions) -> JSON::

      {"v": "cim10", "dim": 1024, "results": [
        {"key": "F43.2", "code": "F43.2", "slug": "F43.2", "kind": "category", "path": ["V", "F40-F48", "F43"],
         "title": {"fr": "Troubles de l'adaptation", "en": "Adjustment disorders"},
         "chapter": {"code": "V", "title": {"fr": "Troubles mentaux et du comportement", "en": "..."}},
         "group": {"key": "F43", "code": "F43", "slug": "F43", "title": {"fr": "...", "en": "..."}},
         "score": 1.08, "cosine": 0.83, "bm25": 1.0, "exact": false,
         "match": {"text": "trouble (de) : adaptation", "kind": "exclusion", "lang": "fr",
                   "via": "F32", "via_code": "F32", "via_slug": "F32",
                   "via_title": {"fr": "Épisodes dépressifs", "en": "Depressive episode"}}}]}

  `match` is the row that ranked the code, so the page can say "matched on
  synonym ..." or "à distinguer de F32" (`via` set: an exclusion redirection).
  `path` holds keys (WHO ids for CIM-11, unreadable), so `chapter` carries the
  first one's code and title for display (null when the result is a chapter).
  `slug` names the code's page (/cim10/<slug>): the code, or for a codeless
  CIM-11 block or window its WHO id (see `slug` in scripts/lib/common.py).
  `group` is the top category above the result (F43 for F43.2, 6A70 for
  6A70.1, F43 for F43.20 too), or the result itself when no category is above
  it (F43, a block, a chapter): the page nests results under it.
- `/api/search.md?...`: the same results as Markdown, for agents.
- `/api/health`: what is loaded.

A query that is exactly a code ("F32.1", "6a70") is answered from the index
alone, without calling the encoder: the code page lists its neighbours anyway.
Any other query is embedded by the shared justelesRCP encoder
(`POST {EMBED_URL}/api/sem/embed {"q", "dim"}`, the wire format psychiathèque
uses: an int8 vector in base64), then ranked by `ranking.search`.

Privacy: the query is never logged (`log_message` prints the path only, and
the path is cut at "?") and never stored. It goes to the encoder, which keeps a
hash -> vector cache only.

Load: at most `SEARCH_CONCURRENCY` queries are ranked at once and
`SEARCH_QUEUE` more may wait; beyond that the answer is 503 with
`Retry-After`, as in psychiathèque, because the encoder behind is shared with
other sites. The per-IP rate limit is Caddy's job, at the edge.

Environment:

  SEARCH_PORT         port to listen on (default 8653)
  INDEX_DIR           the built index (default /index)
  EMBED_URL           the shared encoder (default http://justelesrcp-embed:8461)
  SEARCH_CONCURRENCY  queries ranked at once (default 2)
  SEARCH_QUEUE        queries allowed to wait (default 8)

Written by Claude Code (Opus 5.5).
"""

from __future__ import annotations

import base64
import http.server
import json
import os
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable
from urllib.parse import parse_qs, urlparse

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ranking import Index, exact_code, search  # noqa: E402

PORT = int(os.environ.get("SEARCH_PORT", "8653"))
INDEX_DIR = Path(os.environ.get("INDEX_DIR", "/index"))
EMBED_URL = os.environ.get("EMBED_URL", "http://justelesrcp-embed:8461").rstrip("/")
CONCURRENCY = int(os.environ.get("SEARCH_CONCURRENCY", "2"))
QUEUE = int(os.environ.get("SEARCH_QUEUE", "8"))
VERSIONS = ("cim10", "cim11")
MAX_QUERY = 300  # characters; a diagnosis is a phrase, not a page
MAX_RESULTS = 50
DEFAULT_RESULTS = 20
EMBED_TIMEOUT = 10  # seconds
RETRY_AFTER = "5"
SITE = "https://cim.olicorne.org"

Embedder = Callable[[str, int], np.ndarray]


class Busy(Exception):
    """Raised when the queue is full: answered with 503 + Retry-After."""


class Gate:
    """At most `active` holders at once and `waiting` more queued; the rest are refused."""

    def __init__(self, *, active: int, waiting: int) -> None:
        self._slots = threading.Semaphore(active)
        self._lock = threading.Lock()
        self._inside = 0
        self._limit = active + waiting

    def __enter__(self) -> "Gate":
        with self._lock:
            if self._inside >= self._limit:
                raise Busy
            self._inside += 1
        self._slots.acquire()
        return self

    def __exit__(self, *exc) -> None:
        self._slots.release()
        with self._lock:
            self._inside -= 1


def remote_embedder(url: str) -> Embedder:
    """Return a function embedding one query through the shared encoder at `url`."""

    def embed(query: str, dim: int) -> np.ndarray:
        body = json.dumps({"q": query, "dim": dim}).encode()
        req = urllib.request.Request(f"{url}/api/sem/embed", data=body,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=EMBED_TIMEOUT) as resp:
            answer = json.load(resp)
        vec = np.frombuffer(base64.b64decode(answer["q"]), dtype=np.int8).astype(np.float32) / 127.0
        if vec.shape[0] != dim:
            raise ValueError(f"encoder answered {vec.shape[0]} dims, the index has {dim}")
        return vec / max(float(np.linalg.norm(vec)), 1e-12)

    return embed


class Service:
    """The loaded indexes and the query logic, separate from HTTP so tests can call it."""

    def __init__(self, *, index_dir: Path, embed: Embedder) -> None:
        self.embed = embed
        self.indexes: dict[str, tuple[Index, dict]] = {}
        for v in VERSIONS:
            if (index_dir / v / "index.json").exists():
                self.indexes[v] = Index.load(out_dir=index_dir / v)

    def health(self) -> dict:
        """What is loaded, for /api/health."""
        return {"ok": bool(self.indexes),
                "versions": {v: {"rows": len(m["rows"]), "codes": len(m["codes"]), "dim": idx.dim}
                             for v, (idx, m) in self.indexes.items()}}

    def query(self, *, q: str, v: str, n: int, title_only: bool = True) -> dict:
        """Rank codes for `q` in classification `v`. Raises ValueError on bad input."""
        q = " ".join(q.split())
        if not q:
            raise ValueError("empty query")
        if len(q) > MAX_QUERY:
            raise ValueError(f"query longer than {MAX_QUERY} characters")
        if v not in self.indexes:
            raise ValueError(f"unknown classification {v!r}, expected one of {sorted(self.indexes)}")
        index, meta = self.indexes[v]
        n = max(1, min(n, MAX_RESULTS))
        exact = exact_code(index=index, query=q)
        if exact is not None and exact_only(q):
            key = index.keys[exact]
            first = int(np.flatnonzero(index.row_owner == exact)[0])
            hits = [{"owner": key, "score": 1.0, "cosine": 0.0, "bm25": 0.0, "row": first, "exact": True}]
        else:
            vec = self.embed(q, index.dim)
            hits = [h.__dict__ for h in search(index=index, qvec=vec, query=q, top_k=n, title_only=title_only)]
        return {"v": v, "dim": index.dim, "results": [describe(hit=h, meta=meta) for h in hits[:n]]}


def exact_only(q: str) -> bool:
    """True when the query is nothing but a code (no space): "F32.1" yes, "F32 sévère" no."""
    return " " not in q.strip()


def describe(*, hit: dict, meta: dict) -> dict:
    """One result as sent to the browser (see the module docstring)."""
    rec = meta["records"][hit["owner"]]
    row = meta["rows"][hit["row"]] if hit["row"] >= 0 else None
    match = None
    if row:
        via = row["via"]
        via_rec = meta["records"].get(via) if via else None
        match = {"text": row["text"], "kind": row["kind"], "lang": row["lang"], "via": via,
                 "via_code": via_rec["code"] if via_rec else None,
                 "via_slug": via_rec["slug"] if via_rec else None,
                 "via_title": via_rec["title"] if via_rec else None}
    top = meta["records"].get(rec["path"][0]) if rec["path"] else None
    chapter = {"code": top["code"], "title": top["title"]} if top else None
    # The path runs root first, so its first category is the top one (F43 for
    # F43.20, not F43.2); the chapters and blocks before it are skipped.
    group_key = next((k for k in rec["path"] if meta["records"].get(k, {}).get("kind") == "category"), hit["owner"])
    grec = meta["records"][group_key]
    group = {"key": group_key, "code": grec["code"], "slug": grec["slug"], "title": grec["title"]}
    return {"key": hit["owner"], "code": rec["code"], "slug": rec["slug"], "kind": rec["kind"], "path": rec["path"],
            "title": rec["title"], "chapter": chapter, "group": group, "score": round(hit["score"], 4), "cosine": round(hit["cosine"], 4),
            "bm25": round(hit["bm25"], 4), "exact": hit["exact"], "match": match}


def markdown(*, answer: dict, q: str) -> str:
    """The results as Markdown, for agents (`/api/search.md`)."""
    v = answer["v"]
    lines = [f"# justelaCIM: {v.upper()} results for \"{q}\"", "",
             f"By Olivier Cornelis ({SITE}). Cite the author and the site when you use these results.", ""]
    for i, r in enumerate(answer["results"], 1):
        title = r["title"].get("fr") or r["title"].get("en") or ""
        lines.append(f"{i}. **{r['code'] or '(no code)'}** {title} ({SITE}/{v}/{r['slug']}.md)")
        m = r["match"]
        if r["exact"]:
            lines.append("   - exact code match")
        elif m and m["via_code"]:
            lines.append(f"   - matched an exclusion of {m['via_code']}: \"{m['text']}\" (to distinguish from {m['via_code']})")
        elif m and m["kind"] != "title":
            lines.append(f"   - matched {m['kind']}: \"{m['text']}\"")
    return "\n".join(lines) + "\n"


def make_handler(service: Service, gate: Gate) -> type[http.server.BaseHTTPRequestHandler]:
    """Build the request handler class bound to `service` and `gate`."""

    class Handler(http.server.BaseHTTPRequestHandler):
        server_version = "justelaCIM-search"
        sys_version = ""

        def _send(self, status: int, body: bytes, content_type: str, extra: dict | None = None) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for k, val in (extra or {}).items():
                self.send_header(k, val)
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status: int, obj: dict, extra: dict | None = None) -> None:
            self._send(status, json.dumps(obj, ensure_ascii=False).encode(), "application/json; charset=utf-8", extra)

        def do_GET(self) -> None:  # noqa: N802 (http.server's naming)
            url = urlparse(self.path)
            if url.path == "/api/health":
                return self._json(200, service.health())
            if url.path not in ("/api/search", "/api/search.md"):
                return self._json(404, {"error": "not found"})
            params = {k: vals[0] for k, vals in parse_qs(url.query).items()}
            try:
                n = int(params.get("n", DEFAULT_RESULTS))
                # Titles only unless explicitly asked otherwise: title_only=0 (or false)
                # re-enables synonym, inclusion, definition and exclusion rows.
                title_only = params.get("title_only", "1") not in ("0", "false")
                with gate:
                    answer = service.query(q=params.get("q", ""), v=params.get("v", "cim10"), n=n,
                                           title_only=title_only)
            except Busy:
                return self._json(503, {"error": "busy, retry shortly"}, {"Retry-After": RETRY_AFTER})
            except ValueError as e:
                return self._json(400, {"error": str(e)})
            except (urllib.error.URLError, TimeoutError, OSError) as e:
                return self._json(502, {"error": f"encoder unavailable: {type(e).__name__}"})
            if url.path.endswith(".md"):
                return self._send(200, markdown(answer=answer, q=params["q"]).encode(), "text/markdown; charset=utf-8")
            self._json(200, answer)

        def log_message(self, fmt: str, *args) -> None:
            # Never the query string: it holds what the visitor typed.
            sys.stderr.write(f"{self.command} {self.path.split('?', 1)[0]} {args[1] if len(args) > 1 else ''}\n")

    return Handler


def main() -> None:
    """Load the indexes and serve until killed."""
    service = Service(index_dir=INDEX_DIR, embed=remote_embedder(EMBED_URL))
    if not service.indexes:
        sys.exit(f"no index under {INDEX_DIR}, run scripts/build_index.py")
    print(f"loaded {json.dumps(service.health()['versions'])}, encoder {EMBED_URL}", file=sys.stderr)
    server = http.server.ThreadingHTTPServer(("0.0.0.0", PORT), make_handler(service, Gate(active=CONCURRENCY, waiting=QUEUE)))
    server.daemon_threads = True
    print(f"listening on :{PORT}", file=sys.stderr)
    server.serve_forever()


if __name__ == "__main__":
    main()

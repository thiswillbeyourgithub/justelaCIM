"""Tests for server/search.py: query handling, result shape, the gate, the HTTP layer.

The encoder is replaced by a fake that returns fixed vectors, so these tests
need neither the model nor the network.

Written by Claude Code (Opus 5.5).
"""

import base64
import json
import threading
import urllib.error
import urllib.request
from pathlib import Path

import numpy as np
import pytest

import search
from ranking import Index

DIM = 8


def unit(i: int) -> np.ndarray:
    """A unit vector pointing mostly along axis i, with a negative background so sign bits differ."""
    v = np.full(DIM, -0.01, dtype=np.float32)
    v[i] = 1.0
    return v / np.linalg.norm(v)


ROWS = [
    {"owner": "F32", "via": None, "lang": "fr", "kind": "title", "text": "Épisodes dépressifs"},
    {"owner": "F43.2", "via": None, "lang": "fr", "kind": "title", "text": "Troubles de l'adaptation"},
    {"owner": "F43.2", "via": "F32", "lang": "fr", "kind": "exclusion", "text": "réaction dépressive brève"},
]
CODES = {"F32": "F32", "F43.2": "F43.2"}
RECORDS = {"V": {"code": "V", "slug": "V", "kind": "chapter", "title": {"fr": "Troubles mentaux", "en": "Mental disorders"},
                 "path": []},
           "F32": {"code": "F32", "slug": "F32", "kind": "category", "title": {"fr": "Épisodes dépressifs", "en": "Depressive episode"},
                   "path": ["V"]},
           "F43": {"code": "F43", "slug": "F43", "kind": "category", "title": {"fr": "Réaction à un facteur de stress", "en": "Reaction to stress"},
                   "path": ["V"]},
           "F43.2": {"code": "F43.2", "slug": "F43.2", "kind": "category", "title": {"fr": "Troubles de l'adaptation", "en": "Adjustment disorders"},
                     "path": ["V", "F43"]}}


@pytest.fixture()
def index_dir(tmp_path: Path) -> Path:
    """A two-code cim10 index on disk, as build_index.py writes it."""
    vectors = np.stack([unit(0), unit(1), unit(2)])
    Index.build(vectors=vectors, rows=ROWS, codes=CODES, dim=DIM).save(
        out_dir=tmp_path / "cim10", rows=ROWS, codes=CODES, extra={"v": "cim10", "dim": DIM, "records": RECORDS})
    return tmp_path


class FakeEmbed:
    """Returns `vec` for any query and records the calls."""

    def __init__(self, vec: np.ndarray) -> None:
        self.vec = vec
        self.calls: list[tuple[str, int]] = []

    def __call__(self, query: str, dim: int) -> np.ndarray:
        self.calls.append((query, dim))
        return self.vec


def test_semantic_query_reports_the_matching_exclusion_row(index_dir: Path) -> None:
    embed = FakeEmbed(unit(2))
    svc = search.Service(index_dir=index_dir, embed=embed)
    # Full mode: only there can an exclusion row rank its target.
    answer = svc.query(q="  réaction   brève ", v="cim10", n=5, title_only=False)
    assert embed.calls == [("réaction brève", DIM)]  # whitespace collapsed, cut to the index width
    top = answer["results"][0]
    assert top["code"] == "F43.2" and not top["exact"]
    assert top["match"]["via_code"] == "F32"
    assert top["match"]["via_title"]["en"] == "Depressive episode"
    assert top["title"]["fr"] == "Troubles de l'adaptation"
    assert top["chapter"] == {"code": "V", "title": {"fr": "Troubles mentaux", "en": "Mental disorders"}}


def test_title_only_ignores_non_title_rows(index_dir: Path) -> None:
    """The query vector points at the exclusion row (axis 2). In full mode it ranks
    F43.2; in titles-only mode (the default) it is invisible."""
    svc = search.Service(index_dir=index_dir, embed=FakeEmbed(unit(2)))
    # Full mode: the exclusion row matches, F43.2 comes first with via=F32.
    full = svc.query(q="réaction brève", v="cim10", n=5, title_only=False)
    assert full["results"][0]["code"] == "F43.2"
    assert full["results"][0]["match"]["kind"] == "exclusion"
    # Titles-only: the exclusion row is filtered out of the semantic shortlist.
    titled = svc.query(q="réaction brève", v="cim10", n=5, title_only=True)
    kinds = {r["code"]: r["match"]["kind"] if r["match"] else None for r in titled["results"]}
    assert kinds.get("F43.2") != "exclusion"  # the exclusion row did not rank it
    # The default is titles-only: omitting the parameter behaves like title_only=True.
    default = svc.query(q="réaction brève", v="cim10", n=5)
    assert [r["code"] for r in default["results"]] == [r["code"] for r in titled["results"]]


def test_group_is_the_top_category_above_the_result(index_dir: Path) -> None:
    """The page nests results under `group`: F43.2 under F43, and F32 (no category above) under itself."""
    svc = search.Service(index_dir=index_dir, embed=FakeEmbed(unit(2)))
    groups = {r["code"]: r["group"] for r in svc.query(q="réaction brève", v="cim10", n=5)["results"]}
    assert groups["F43.2"] == {"key": "F43", "code": "F43", "slug": "F43",
                               "title": {"fr": "Réaction à un facteur de stress", "en": "Reaction to stress"}}
    assert groups["F32"]["key"] == "F32"


def test_bare_code_skips_the_encoder(index_dir: Path) -> None:
    embed = FakeEmbed(unit(0))
    answer = search.Service(index_dir=index_dir, embed=embed).query(q="f432", v="cim10", n=5)
    assert embed.calls == []
    assert [r["code"] for r in answer["results"]] == ["F43.2"]
    assert answer["results"][0]["exact"]


def test_code_with_words_still_ranks_semantically(index_dir: Path) -> None:
    embed = FakeEmbed(unit(0))
    answer = search.Service(index_dir=index_dir, embed=embed).query(q="F43.2 adaptation", v="cim10", n=5)
    assert len(embed.calls) == 1
    # "F43.2 adaptation" is not a code as a whole, so no exact jump: the vector (F32's) decides.
    assert answer["results"][0]["code"] == "F32"
    assert not any(r["exact"] for r in answer["results"])


@pytest.mark.parametrize("q,v", [("", "cim10"), ("x" * 301, "cim10"), ("dépression", "cim11")])
def test_bad_input_is_a_value_error(index_dir: Path, q: str, v: str) -> None:
    with pytest.raises(ValueError):
        search.Service(index_dir=index_dir, embed=FakeEmbed(unit(0))).query(q=q, v=v, n=5)


def test_gate_refuses_beyond_active_plus_waiting() -> None:
    gate = search.Gate(active=1, waiting=0)
    with gate:
        with pytest.raises(search.Busy):
            gate.__enter__()
    with gate:  # the slot was released
        pass


def test_markdown_cites_the_author_and_links_code_pages(index_dir: Path) -> None:
    # Full mode: the exclusion row ranks F43.2, hence the "to distinguish from" line.
    answer = search.Service(index_dir=index_dir, embed=FakeEmbed(unit(2))).query(q="brève", v="cim10", n=5, title_only=False)
    md = search.markdown(answer=answer, q="brève")
    assert "Olivier Cornelis" in md
    assert "https://cim.olicorne.org/cim10/F43.2.md" in md
    assert "to distinguish from F32" in md


def test_remote_embedder_decodes_int8_base64(monkeypatch: pytest.MonkeyPatch) -> None:
    raw = np.array([127, 0, -127, 0, 0, 0, 0, 0], dtype=np.int8)

    class Resp:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return json.dumps({"q": base64.b64encode(raw.tobytes()).decode(), "dim": DIM}).encode()

    sent = {}

    def fake_urlopen(req, timeout):
        sent["body"] = json.loads(req.data)
        sent["url"] = req.full_url
        return Resp()

    monkeypatch.setattr(search.urllib.request, "urlopen", fake_urlopen)
    vec = search.remote_embedder("http://enc:1")("dépression", DIM)
    assert sent == {"body": {"q": "dépression", "dim": DIM}, "url": "http://enc:1/api/sem/embed"}
    np.testing.assert_allclose(vec[:3], [0.7071, 0, -0.7071], atol=1e-4)


def test_http_routes_and_status_codes(index_dir: Path) -> None:
    svc = search.Service(index_dir=index_dir, embed=FakeEmbed(unit(2)))
    server = search.http.server.ThreadingHTTPServer(("127.0.0.1", 0), search.make_handler(svc, search.Gate(active=1, waiting=0)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        # Full mode must be asked for explicitly: the API default is titles-only.
        with urllib.request.urlopen(f"{base}/api/search?q=br%C3%A8ve&v=cim10&title_only=0") as r:
            assert json.load(r)["results"][0]["code"] == "F43.2"
        with urllib.request.urlopen(f"{base}/api/search?q=br%C3%A8ve&v=cim10") as r:
            default = json.load(r)
        with urllib.request.urlopen(f"{base}/api/search?q=br%C3%A8ve&v=cim10&title_only=1") as r:
            assert json.load(r)["results"] == default["results"]  # omitting the param == title_only=1
        # no v: CIM-10, the site's default (it was CIM-11, which this index lacks: 400)
        with urllib.request.urlopen(f"{base}/api/search?q=br%C3%A8ve") as r:
            assert json.load(r)["v"] == "cim10"
        with urllib.request.urlopen(f"{base}/api/search.md?q=br%C3%A8ve&v=cim10") as r:
            assert r.headers["Content-Type"].startswith("text/markdown")
        with urllib.request.urlopen(f"{base}/api/health") as r:
            assert json.load(r)["versions"]["cim10"]["codes"] == 2
        for path, status in [("/api/search?v=cim10", 400), ("/nope", 404)]:
            with pytest.raises(urllib.error.HTTPError) as e:
                urllib.request.urlopen(base + path)
            assert e.value.code == status
    finally:
        server.shutdown()

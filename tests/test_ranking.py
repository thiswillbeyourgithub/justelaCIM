"""Tests for server/ranking.py on a hand-made index of four codes.

Vectors are built so the geometry is obvious: each code owns a direction (an axis
of a 16-dim space) and a query is "close to" a code by sharing its axis.

Written by Claude Code (Opus 5.5).
"""

import numpy as np

from ranking import BM25, Index, code_key, quantize, search, supplementary_keys, tokens

DIM = 16


def unit(*axes: float) -> np.ndarray:
    """A 16-dim vector with weight on the given axes, L2-normalised.

    The other axes get a small NEGATIVE value: the 1-bit pass only sees signs, so
    a vector's bits are then exactly its own axes (unit(1, 0.3) -> bits 0 and 1).
    """
    v = np.full(DIM, -0.01, dtype=np.float32)
    for i, w in enumerate(axes):
        v[i] += w
    return v / np.linalg.norm(v)


ROWS = [
    {"owner": "F32", "text": "Épisodes dépressifs", "kind": "title"},
    {"owner": "F32.1", "text": "Épisode dépressif moyen", "kind": "title"},
    {"owner": "F43.2", "text": "Troubles de l'adaptation", "kind": "title"},
    {"owner": "F43.2", "text": "Choc culturel", "kind": "synonym"},
    {"owner": "F41.0", "text": "Trouble panique", "kind": "title"},
]
CODES = {"F32": "F32", "F32.1": "F32.1", "F43.2": "F43.2", "F41.0": "F41.0"}
VECTORS = np.stack([unit(1, 0, 0, 0), unit(0.9, 0.3, 0, 0), unit(0, 0, 1, 0), unit(0, 0, 0.8, 0.5),
                    unit(0, 0, 0, 0, 1)])


def make_index() -> Index:
    return Index.build(vectors=VECTORS, rows=ROWS, codes=CODES, dim=DIM)


def test_tokens_and_code_key_fold() -> None:
    # Each word gives its French and English stems, deduplicated ("episod" twice is kept once).
    assert tokens("Épisode dépressif (F32.1)") == ["episod", "depress", "depressif", "f32", "1"]
    # Typed without accents, or in English, a word still meets its accented French form.
    assert set(tokens("deprime")) & set(tokens("déprimé"))
    assert set(tokens("depression")) & set(tokens("dépressif"))
    assert code_key(" f32.1") == code_key("F321") == "F321"


def test_quantize_cuts_renormalises_and_packs_signs() -> None:
    vec = np.array([[0.6, -0.8, 0.0, 0.0]], dtype=np.float16)
    bits, q8 = quantize(vec, dim=2)
    assert q8.tolist() == [[76, -102]]  # 0.6*127, -0.8*127, already unit at width 2
    assert bits.tolist() == [[0b10000000]]  # MSB first: + then -


def test_semantic_ranking_maxpools_per_code() -> None:
    # Full mode: F43.2 owns two rows near the query, its synonym (row 3) closer than its title.
    hits = search(index=make_index(), qvec=unit(0, 0, 0.7, 0.6), query="ras", bm25_weight=0.0, title_only=False)
    # F43.2 owns two rows near the query: it appears once, with its best row (row 3).
    assert hits[0].owner == "F43.2" and hits[0].row == 3
    assert [h.owner for h in hits].count("F43.2") == 1


def test_bm25_breaks_a_semantic_tie() -> None:
    # The query vector sits halfway between F32 and F32.1; the words pick F32.1.
    q = unit(1, 0.15, 0, 0)
    assert search(index=make_index(), qvec=q, query="", bm25_weight=0.0)[0].owner == "F32"
    assert search(index=make_index(), qvec=q, query="dépressif moyen", bm25_weight=0.5)[0].owner == "F32.1"


def test_exact_code_comes_first() -> None:
    hits = search(index=make_index(), qvec=unit(1, 0, 0, 0), query="f41.0")
    assert hits[0].owner == "F41.0" and hits[0].exact
    assert hits[0].score > hits[1].score and np.isfinite(hits[0].score)
    assert [h.owner for h in hits].count("F41.0") == 1


def test_letters_alone_are_never_a_code() -> None:
    idx = Index.build(vectors=VECTORS[:1], rows=ROWS[:1], codes={"F32": "V"}, dim=DIM)
    assert not search(index=idx, qvec=unit(1), query="v")[0].exact


def test_shortlist_smaller_than_corpus() -> None:
    hits = search(index=make_index(), qvec=unit(0, 0, 0, 0, 1), query="", shortlist=2, bm25_weight=0.0)
    assert hits[0].owner == "F41.0" and len(hits) <= 2


def test_save_load_roundtrip(tmp_path) -> None:
    idx = make_index()
    idx.save(out_dir=tmp_path, rows=ROWS, codes=CODES, extra={"titles": {"F32": "x"}})
    back, meta = Index.load(out_dir=tmp_path)
    q = unit(0, 0, 0, 0, 1)
    assert meta["rows"] == ROWS and meta["titles"] == {"F32": "x"}
    assert [h.owner for h in search(index=back, qvec=q, query="panique")] == \
           [h.owner for h in search(index=idx, qvec=q, query="panique")]


def test_bm25_rare_terms_weigh_more() -> None:
    bm = BM25.build(docs=[["trouble panique"], ["trouble adaptation"], ["trouble humeur"]])
    s = bm.scores(query="trouble panique")
    assert s[0] > s[1] == s[2] > 0
    assert not bm.scores(query="absent").any()


def test_lexical_candidates_reach_codes_the_semantic_pass_missed() -> None:
    # The query vector points at F41.0 only, and the Hamming shortlist keeps 1 row:
    # without step 5, F43.2 cannot appear; with it, its title words bring it in.
    q = unit(0, 0, 0, 0, 1)
    off = search(index=make_index(), qvec=q, query="adaptation", shortlist=1, lexical=0)
    on = search(index=make_index(), qvec=q, query="adaptation", shortlist=1, lexical=5)
    assert "F43.2" not in [h.owner for h in off]
    got = {h.owner: h for h in on}
    assert got["F43.2"].bm25 == 1.0 and got["F43.2"].row == 2  # cosine from its best row


def test_supplementary_chapters_are_demoted() -> None:
    records = {"X": {"code": "X", "path": []}, "XE1": {"code": "XE1", "path": ["X"]},
               "06": {"code": "06", "path": []}, "6A70": {"code": "6A70", "path": ["06"]}}
    assert supplementary_keys(v="cim11", records=records) == {"XE1"}
    assert supplementary_keys(v="cim10", records={"V": {"code": "V", "path": []},
                                                  "F32": {"code": "F32", "path": ["V"]}}) == set()
    idx = Index.build(vectors=VECTORS, rows=ROWS, codes=CODES, dim=DIM, supplementary={"F32"})
    q = unit(1, 0.15, 0, 0)  # nearest F32, then F32.1
    assert search(index=idx, qvec=q, query="", demote=0.0)[0].owner == "F32"
    assert search(index=idx, qvec=q, query="", demote=0.5)[0].owner == "F32.1"


def test_asking_fewer_results_returns_a_prefix() -> None:
    # F32 has the best raw cosine but is demoted below F32.1. The pool used to be cut
    # at top_k by raw cosine, so top_k=1 kept only F32 and returned it, while top_k=4
    # returned F32.1 first: the number of results asked changed the order.
    idx = Index.build(vectors=VECTORS, rows=ROWS, codes=CODES, dim=DIM, supplementary={"F32"})
    q = unit(1, 0.15, 0, 0)
    full = [h.owner for h in search(index=idx, qvec=q, query="", demote=0.5, top_k=4)]
    assert full[0] == "F32.1"
    for k in (1, 2, 3):
        assert [h.owner for h in search(index=idx, qvec=q, query="", demote=0.5, top_k=k)] == full[:k]


def test_title_only_ignores_synonym_rows() -> None:
    # F32 owns a title (row 0, axis 0) and a synonym (row 1, axis 1). The query
    # points at the synonym. With title_only the synonym row is invisible, so
    # F32 can only match through its title row.
    rows = [
        {"owner": "F32", "text": "Épisodes dépressifs", "kind": "title"},
        {"owner": "F32", "text": "Tentative de suicide", "kind": "synonym"},
        {"owner": "F41.0", "text": "Trouble panique", "kind": "title"},
    ]
    codes = {"F32": "F32", "F41.0": "F41.0"}
    vectors = np.stack([unit(1, 0, 0, 0), unit(0, 1, 0, 0), unit(0, 0, 1, 0)])
    idx = Index.build(vectors=vectors, rows=rows, codes=codes, dim=DIM)
    q = unit(0, 1, 0, 0)  # points at the synonym row
    # Full mode: the synonym row (row 1) is the best match for F32.
    f32 = next(h for h in search(index=idx, qvec=q, query="", bm25_weight=0.0, title_only=False) if h.owner == "F32")
    assert f32.row == 1
    # title_only: the synonym row is filtered out, F32 matches via its title (row 0).
    f32 = next(h for h in search(index=idx, qvec=q, query="", bm25_weight=0.0, title_only=True) if h.owner == "F32")
    assert f32.row == 0

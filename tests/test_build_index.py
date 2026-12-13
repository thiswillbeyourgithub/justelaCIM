"""Tests for scripts/build_index.py: code vectors and neighbour selection.

Written by Claude Code (Opus 5.5).
"""

import numpy as np

from build_index import code_vectors, nearest


def test_code_vectors_average_own_rows_only() -> None:
    rows = [{"owner": "A", "via": None}, {"owner": "A", "via": None}, {"owner": "A", "via": "B"},
            {"owner": "B", "via": None}]
    vectors = np.array([[1, 0], [0, 1], [-1, 0], [0, 1]], dtype=np.float16)
    vecs = code_vectors(rows=rows, vectors=vectors, keys=["A", "B", "C"])
    np.testing.assert_allclose(vecs[0], [0.7071, 0.7071], atol=1e-3)  # the via row is ignored
    np.testing.assert_allclose(vecs[1], [0, 1])
    assert not vecs[2].any()  # no rows: zero vector, never a strong neighbour


def test_nearest_skips_family_and_orders_by_cosine() -> None:
    pool = np.array([[1, 0], [0.9, 0.436], [0.6, 0.8], [0, 1]], dtype=np.float32)
    # Query 0's family is itself and index 1 (say its child): the best remaining is 2.
    got = nearest(queries=pool[:1], pool=pool, k=2, skip=[{0, 1}])
    assert [j for j, _ in got[0]] == [2, 3]
    assert got[0][0][1] == 0.6


def test_nearest_without_skip_includes_itself() -> None:
    pool = np.eye(3, dtype=np.float32)
    assert nearest(queries=pool, pool=pool, k=1)[2] == [(2, 1.0)]


def test_slug_prefers_code_then_block_id_then_id() -> None:
    from lib.common import slug

    assert slug({"v": "cim10", "code": "F30-F39"}) == "F30-F39"
    assert slug({"v": "cim11", "id": "578635574/other", "code": "6A70.Y", "block_id": None}) == "6A70.Y"
    assert slug({"v": "cim11", "id": "588616678", "code": "", "block_id": "BlockL1-1A0"}) == "BlockL1-1A0"
    assert slug({"v": "cim11", "id": "1435254666/unspecified", "code": "", "block_id": None}) == "1435254666-unspecified"

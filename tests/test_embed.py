"""Tests for scripts/embed.py: the digest gate and the dedup/reorder around the encoder.

The real encoder is not loaded here (it needs the sibling checkout and a 568 MB
model); a fake one that returns a vector derived from each text is enough to
check that every row gets back the vector of ITS text, in row order.

Written by Claude Code (Opus 5.5).
"""

import numpy as np

from embed import CHUNK, bake_digest, embed_unique


class FakeEncoder:
    """Stands in for onnx_embed.Encoder: one 4-dim vector per text, from its length and first char."""

    passage_prefix = "Document: "
    full_dim = 0

    def __init__(self) -> None:
        self.seen: list[str] = []

    def encode(self, texts, prefix="", batch_size=32, width=None):
        assert width == 0, "the bake must ask for the full model width"
        self.seen.extend(texts)
        return np.array([[len(t), ord(t[0]), 0.0, 1.0] for t in texts], dtype=np.float32)


def test_embed_unique_dedups_and_keeps_row_order() -> None:
    texts = ["bb", "a", "bb", "cccc", "a"]
    enc = FakeEncoder()
    out = embed_unique(encoder=enc, texts=texts, batch_size=8)
    assert sorted(enc.seen) == ["a", "bb", "cccc"]  # each distinct text encoded once
    assert out.dtype == np.float16 and out.shape == (5, 4)
    assert [int(row[0]) for row in out] == [2, 1, 2, 4, 1]
    assert [int(row[1]) for row in out] == [ord("b"), ord("a"), ord("b"), ord("c"), ord("a")]


def test_embed_unique_spans_several_chunks() -> None:
    texts = [f"t{i}" for i in range(CHUNK + 5)]
    out = embed_unique(encoder=FakeEncoder(), texts=texts, batch_size=8)
    assert [int(row[0]) for row in out] == [len(t) for t in texts]


def test_bake_digest_changes_with_any_input() -> None:
    base = dict(model="m", weights="default", prefix="Document: ", texts=["ab", "c"])
    d = bake_digest(**base)
    assert d == bake_digest(**base)
    assert d != bake_digest(**{**base, "texts": ["a", "bc"]})  # separator matters
    assert d != bake_digest(**{**base, "weights": "model.onnx"})
    assert d != bake_digest(**{**base, "prefix": ""})

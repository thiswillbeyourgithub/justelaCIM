"""Ranking core: turn a query vector plus the query text into ranked codes.

Shared by the search service (`server/search.py`, on the VPS) and the offline
evaluation (`scripts/eval.py`), so what the eval measures is exactly what the
site serves. Depends on numpy and the standard library only, because the
service container installs nothing else.

One `Index` holds one classification (cim10 or cim11). A query goes through:

1. exact code: "f32.1", "F321", "6a70" jump straight to that code;
2. Hamming pass on 1-bit vectors, keeping the `shortlist` closest rows;
3. int8 rescoring of those rows (a real cosine, to about 1/127);
4. max-pool per owner code: a code scores as well as its best row, so one
   precise synonym among twenty is enough to raise it;
5. BM25 over each candidate code's own texts, accent and case folded, added as
   `cosine + bm25_weight * bm25 / best_bm25`, so 0 means pure semantics and the
   weight reads as "how much a perfect lexical match is worth in cosine".

Example, with a 1024-dim index of 51 204 CIM-10 rows::

    bits.shape == (51204, 128)   # uint8, 1 bit per dim, 6.5 MB
    q8.shape   == (51204, 1024)  # int8, 52 MB, memory-mapped by the service
    search(index=idx, qvec=np.ndarray (1024,), query="trouble de l'adaptation")
    -> [Hit(owner="F43.2", score=1.18, cosine=0.81, bm25=1.0, row=40312, exact=False), ...]

Written by Claude Code (Opus 5.5).
"""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from text import fold

# Rows kept by the Hamming pass. 2000 of 300k is generous: the 1-bit pass only has
# to keep the true best rows somewhere in the shortlist, the int8 pass orders them.
SHORTLIST = 2000
# Codes returned. The UI shows fewer; the rest serve "more results".
TOP_K = 50
# BM25 constants, the textbook values. Documents are whole codes (all their
# titles, synonyms, definitions), so lengths vary a lot and b matters.
BM25_K1 = 1.2
BM25_B = 0.75
# Default lexical weight, until eval.py picks one (see DESIGN.md "Evaluation").
BM25_WEIGHT = 0.1
TOKEN_RE = re.compile(r"\w+")


def tokens(text: str) -> list[str]:
    """Folded word tokens: "Épisode dépressif (F32.1)" -> ["episode", "depressif", "f32", "1"]."""
    return TOKEN_RE.findall(fold(text))


def code_key(text: str) -> str:
    """Normalise a code for lookup: "f32.1 " and "F321" both give "F321".

    Dots and spaces are dropped so a user who types the code without its dot still
    lands on it; ICD-10 and ICD-11 have no two codes that differ only by a dot.
    """
    return re.sub(r"[\s.]", "", text).upper()


def quantize(vectors: np.ndarray, *, dim: int) -> tuple[np.ndarray, np.ndarray]:
    """Cut full-width vectors to `dim` (MRL), renormalise, and quantise twice.

    The int8 formula is justelesRCP's canonical one (`round(v * 127)` clamped to
    [-127, 127], see its src/build.py `quantize_int8`), vectorised here; the bits
    are the signs packed MSB first (numpy's packbits default, same as its
    `quantize_binary`).

    Parameters
    ----------
    vectors : np.ndarray
        (n, full_dim) float16 or float32, L2-normalised at full width.
    dim : int
        Kept width, at most full_dim. Jina v5 is Matryoshka trained, so a prefix of
        the vector is itself a usable embedding once renormalised.

    Returns
    -------
    tuple[np.ndarray, np.ndarray]
        (bits uint8 (n, dim/8), q8 int8 (n, dim)).
    """
    cut = vectors[:, :dim].astype(np.float32)
    cut /= np.maximum(np.linalg.norm(cut, axis=1, keepdims=True), 1e-12)
    q8 = np.clip(np.rint(cut * 127), -127, 127).astype(np.int8)
    bits = np.packbits(cut > 0, axis=1)
    return bits, q8


@dataclass
class BM25:
    """Okapi BM25 where one document is one owner code (all its row texts together).

    Document frequencies are over the whole classification, built once at load,
    while scoring only ever looks at the few dozen candidate codes of a query.
    """

    tf: list[Counter]
    length: np.ndarray
    idf: dict[str, float]
    avg: float

    @classmethod
    def build(cls, *, docs: list[list[str]]) -> "BM25":
        """Index `docs`, each a list of texts for one owner."""
        tf = [Counter(t for text in texts for t in tokens(text)) for texts in docs]
        length = np.array([sum(c.values()) for c in tf], dtype=np.float32)
        df = Counter(t for c in tf for t in c)
        n = len(tf)
        # The "+1" Lucene variant: never negative, even for a token in most codes.
        idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}
        return cls(tf=tf, length=length, idf=idf, avg=float(length.mean()) if n else 1.0)

    def score(self, *, query: str, owners: np.ndarray) -> np.ndarray:
        """BM25 of `query` against each of `owners` (indices into the documents)."""
        terms = [t for t in dict.fromkeys(tokens(query)) if t in self.idf]
        out = np.zeros(len(owners), dtype=np.float32)
        for i, o in enumerate(owners):
            tf, norm = self.tf[o], BM25_K1 * (1 - BM25_B + BM25_B * self.length[o] / self.avg)
            out[i] = sum(self.idf[t] * tf[t] * (BM25_K1 + 1) / (tf[t] + norm) for t in terms if t in tf)
        return out


@dataclass
class Hit:
    """One ranked code. `row` is its best-matching row, shown as "matched on ...". """

    owner: str
    score: float
    cosine: float
    bm25: float
    row: int
    exact: bool = False


@dataclass
class Index:
    """One classification's searchable index.

    Attributes
    ----------
    bits, q8 : np.ndarray
        Row vectors, see `quantize`. Row i is row i of `rows_<v>.jsonl`.
    row_owner : np.ndarray
        (n,) int32, index into `keys` of the code each row belongs to.
    keys : list[str]
        Owner keys: the code for cim10, the WHO linearization id for cim11.
    codes : dict[str, int]
        `code_key(code)` -> index into `keys`, for the exact-code jump.
    """

    bits: np.ndarray
    q8: np.ndarray
    row_owner: np.ndarray
    keys: list[str]
    codes: dict[str, int]
    bm25: BM25 = field(repr=False)

    @classmethod
    def build(cls, *, vectors: np.ndarray, rows: list[dict], codes: dict[str, str], dim: int) -> "Index":
        """Assemble an index in memory (eval.py) from what build_index.py also saves.

        Parameters
        ----------
        vectors : np.ndarray
            (n, full_dim) baked vectors, row-aligned with `rows`.
        rows : list[dict]
            Rows with at least "owner" and "text".
        codes : dict[str, str]
            Owner key -> its code ("" for a codeless ICD-11 entity). Its order fixes `keys`.
        dim : int
            Index width.
        """
        bits, q8 = quantize(vectors, dim=dim)
        return cls.from_parts(bits=bits, q8=q8, rows=rows, codes=codes)

    @classmethod
    def from_parts(cls, *, bits: np.ndarray, q8: np.ndarray, rows: list[dict], codes: dict[str, str]) -> "Index":
        """Assemble an index from already quantised arrays (the service's load path)."""
        keys = list(codes)
        position = {k: i for i, k in enumerate(keys)}
        row_owner = np.array([position[r["owner"]] for r in rows], dtype=np.int32)
        docs: list[list[str]] = [[] for _ in keys]
        for r in rows:
            docs[position[r["owner"]]].append(r["text"])
        lookup = {code_key(c): position[k] for k, c in codes.items() if c}
        return cls(bits=bits, q8=q8, row_owner=row_owner, keys=keys, codes=lookup, bm25=BM25.build(docs=docs))

    def save(self, *, out_dir: Path, rows: list[dict], codes: dict[str, str], extra: dict | None = None) -> None:
        """Write the arrays and the tables that `load` reads back.

        `extra` holds whatever else the service needs to answer without another
        lookup (titles, paths), stored next to "codes" and "rows" in index.json.
        """
        out_dir.mkdir(parents=True, exist_ok=True)
        np.save(out_dir / "bits.npy", self.bits)
        np.save(out_dir / "q8.npy", self.q8)
        meta = {**(extra or {}), "codes": codes, "rows": rows}
        (out_dir / "index.json").write_text(json.dumps(meta, ensure_ascii=False, separators=(",", ":")))

    @classmethod
    def load(cls, *, out_dir: Path) -> tuple["Index", dict]:
        """Read an index saved by `save`, with index.json's content.

        q8 is memory-mapped: only the shortlisted rows are ever read from disk.
        """
        meta = json.loads((out_dir / "index.json").read_text())
        idx = cls.from_parts(bits=np.load(out_dir / "bits.npy"), q8=np.load(out_dir / "q8.npy", mmap_mode="r"),
                             rows=meta["rows"], codes=meta["codes"])
        return idx, meta

    @property
    def dim(self) -> int:
        """Vector width the query must be cut to."""
        return int(self.q8.shape[1])


def exact_code(*, index: Index, query: str) -> int | None:
    """Owner index of the code the query spells, if it is one.

    A query must hold a digit to count as a code: ICD-10 chapters are Roman
    numerals ("I", "V", "X"), which a one-letter query would otherwise hit.
    """
    if not any(c.isdigit() for c in query):
        return None
    return index.codes.get(code_key(query))


def search(*, index: Index, qvec: np.ndarray, query: str, top_k: int = TOP_K, shortlist: int = SHORTLIST,
           bm25_weight: float = BM25_WEIGHT) -> list[Hit]:
    """Rank codes for one query. See the module docstring for the steps.

    Parameters
    ----------
    index : Index
        The classification to search.
    qvec : np.ndarray
        (index.dim,) float32 query embedding, L2-normalised at that width.
    query : str
        The raw query text, for the exact-code jump and BM25.
    top_k, shortlist, bm25_weight
        See the module constants.

    Returns
    -------
    list[Hit]
        Best first. An exact code, if any, comes first whatever its score.
    """
    n = len(index.row_owner)
    qbits = np.packbits(qvec > 0)
    # Hamming distance = popcount(row XOR query); fewer differing signs = closer.
    dist = np.bitwise_count(np.bitwise_xor(index.bits, qbits)).sum(axis=1, dtype=np.int32)
    keep = min(shortlist, n)
    short = np.argpartition(dist, keep - 1)[:keep] if keep < n else np.arange(n)
    short.sort()  # ascending row order reads the memory-mapped q8 front to back
    cos = (np.asarray(index.q8[short], dtype=np.float32) @ qvec.astype(np.float32)) / 127.0

    # Max-pool per owner: visit rows best first and keep the first row seen per owner.
    order = np.argsort(-cos)
    owners = index.row_owner[short[order]]
    _, first = np.unique(owners, return_index=True)
    first.sort()  # back to best-first order
    best = first[:top_k]
    cand_owner, cand_cos, cand_row = owners[best], cos[order[best]], short[order[best]]

    lex = index.bm25.score(query=query, owners=cand_owner)
    top = float(lex.max()) if len(lex) else 0.0
    lex_norm = lex / top if top > 0 else lex
    scores = cand_cos + bm25_weight * lex_norm
    hits = [Hit(owner=index.keys[o], score=float(s), cosine=float(c), bm25=float(b), row=int(r))
            for o, s, c, b, r in zip(cand_owner, scores, cand_cos, lex_norm, cand_row)]
    hits.sort(key=lambda h: -h.score)

    exact = exact_code(index=index, query=query)
    if exact is not None:
        key = index.keys[exact]
        found = [h for h in hits if h.owner == key]
        if found:
            head = found[0]
        else:  # the code itself was not among the semantic candidates: show its first row (its title)
            rows = np.flatnonzero(index.row_owner == exact)
            head = Hit(owner=key, score=0.0, cosine=0.0, bm25=0.0, row=int(rows[0]) if len(rows) else -1)
        # Finite on purpose (JSON has no infinity): just above the best semantic score.
        head.score, head.exact = (hits[0].score if hits else 0.0) + 1.0, True
        hits = [head] + [h for h in hits if h.owner != key][:top_k - 1]
    return hits

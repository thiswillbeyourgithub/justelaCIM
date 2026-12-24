"""Ranking core: turn a query vector plus the query text into ranked codes.

Shared by the search service (`server/search.py`, on the VPS) and the offline
evaluation (`scripts/eval.py`), so what the eval measures is exactly what the
site serves. Depends on numpy and snowballstemmer (pure Python, no compiled
part) only, so the service container stays small.

One `Index` holds one classification (cim10 or cim11). A query goes through:

1. exact code: "f32.1", "F321", "6a70" jump straight to that code;
2. Hamming pass on 1-bit vectors, keeping the `shortlist` closest rows;
3. int8 rescoring of those rows (a real cosine, to about 1/127);
4. max-pool per owner code: a code scores as well as its best row, so one
   precise synonym among twenty is enough to raise it. The `POOL` best codes go on,
   however few results were asked for: cutting at the asked count here, by raw
   cosine, let steps 5 and 6 reorder only that many, so `n` changed the order
   ("deprime": n=3 put 6A7Z first, n=20 put FA70.2 above it, as the X-chapter rows
   that filled the n=3 pool were demoted afterwards). Asking for fewer results now
   returns a prefix of asking for more;
5. lexical candidates: BM25 over the WHOLE classification (not only the semantic
   candidates) adds its `lexical` best codes, their cosine computed on all their
   rows. Without this a one-word query fails on surface look-alikes: the encoder
   puts "varicelle" nearer to "Varices" (cosine 0.51) than to the title
   "Varicelle" itself (0.41), so 1E90 never reached the semantic shortlist and
   BM25, which only rescored that shortlist, could not bring it back;
6. score = `cosine + bm25_weight * bm25 / best_bm25 - demote * supplementary`:
   0 for bm25_weight means pure semantics and the weight reads as "how much a
   perfect lexical match is worth in cosine"; `supplementary` is 1 for the ICD-11
   chapters that are never a diagnosis on their own (X extension codes,
   V functioning, 26 traditional medicine). Chapter X alone is 18% of the ICD-11
   rows (50 805 of 279 010), short titles of everyday words ("Diminution de la
   pression"), and without the demotion it filled the top of "dépression".

By default (`title_only=True`, what the service and the eval run) only rows of
kind "title" take part in steps 2 to 5: synonym, inclusion, definition and
exclusion rows are filtered out of the shortlist, and a titles-only BM25
(`Index.bm25_title`) replaces the full one. Pass `title_only=False` for the
full mode, where any row can raise its code (step 4's "one precise synonym").

Tokens are folded (case, accents) and stemmed in French AND English (each word
gives both Snowball stems), so "dépression", "depression" and "dépressif" meet on
"depress", and "deprime" (typed without accents) meets "déprimé" on "deprim".

Example, with a 1024-dim index of 51 204 CIM-10 rows::

    bits.shape == (51204, 128)   # uint8, 1 bit per dim, 6.5 MB
    q8.shape   == (51204, 1024)  # int8, 52 MB, memory-mapped by the service
    search(index=idx, qvec=np.ndarray (1024,), query="trouble de l'adaptation")
    -> [Hit(owner="F43.2", score=1.18, cosine=0.81, bm25=1.0, row=40312, exact=False), ...]

Written by Claude Code (Opus 5.5).
"""

from __future__ import annotations

import functools
import json
import math
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import snowballstemmer

from text import fold

# Rows kept by the Hamming pass. 2000 of 300k is generous: the 1-bit pass only has
# to keep the true best rows somewhere in the shortlist, the int8 pass orders them.
SHORTLIST = 2000
# Codes returned by default. The UI asks for fewer.
TOP_K = 50
# Semantic candidates scored in steps 5 and 6, whatever top_k is (see step 4). Equal
# to TOP_K so the eval (which asks for TOP_K) measures exactly what the UI ranks.
POOL = 50
# BM25 constants, the textbook values. Documents are whole codes (all their
# titles, synonyms, definitions), so lengths vary a lot and b matters.
BM25_K1 = 1.2
BM25_B = 0.75
# Lexical weight, picked with eval.py together with LEXICAL and DEMOTE (numbers in
# DESIGN.md "Evaluation"): 0.2 is the best cim11 MRR and R@10 of 0, 0.1, 0.2, 0.3.
BM25_WEIGHT = 0.2
# Codes added from the whole-classification BM25 (step 5). A handful is enough: they
# only have to contain the code whose title IS the query word.
LEXICAL = 50
# Score taken off the codes of a supplementary chapter (step 6), and those chapters
# per classification, by chapter code. Per classification because "V" is ICD-10's
# mental disorders chapter and ICD-11's functioning section.
DEMOTE = 0.1
SUPPLEMENTARY = {"cim11": frozenset({"X", "V", "26"})}
TOKEN_RE = re.compile(r"\w+")
_STEMMERS = (snowballstemmer.stemmer("french"), snowballstemmer.stemmer("english"))


@functools.lru_cache(maxsize=None)
def stems(word: str) -> tuple[str, ...]:
    """The folded French and English stems of one lowercase word, deduplicated.

    Stemmed before folding: the French stemmer reads accents ("déprimé" -> "déprim",
    while the folded "deprime" would give "deprime"), and only then are they folded
    away. Cached because a classification has a few hundred thousand words but only
    some tens of thousands distinct ones.

    "dépressive" -> ("depress",); "varicella" -> ("varicel", "varicella").
    """
    return tuple(dict.fromkeys(fold(st.stemWord(word)) for st in _STEMMERS))


def tokens(text: str) -> list[str]:
    """Folded, stemmed word tokens: "Épisode dépressif (F32.1)" -> ["episod", "depress", "f32", "1"]."""
    return [t for w in TOKEN_RE.findall(text.lower()) for t in stems(w)]


def supplementary_keys(*, v: str, records: dict[str, dict]) -> set[str]:
    """Owner keys of `v` that sit in a supplementary chapter (see SUPPLEMENTARY).

    `records` is key -> record with "code" and "path" (root first), as in index.json.
    """
    chapters = SUPPLEMENTARY.get(v, frozenset())
    return {k for k, r in records.items()
            if r["path"] and records.get(r["path"][0], {}).get("code") in chapters}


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

    Stored as postings in CSR form: the documents holding term t are
    `owners[ptr[t]:ptr[t + 1]]`, with their term counts in `tf`. Scoring a query
    then touches only the postings of its few terms, so the whole classification
    is scored at once (step 5) in about a millisecond. For 3 documents:

        terms == {"troubl": 0, "panique": 1, ...}
        ptr == [0, 3, 4, ...]; owners[0:3] == [0, 1, 2]  # "troubl" is in all three
    """

    terms: dict[str, int]
    ptr: np.ndarray
    owners: np.ndarray
    tf: np.ndarray
    idf: np.ndarray
    norm: np.ndarray  # per document, BM25_K1 * (1 - b + b * length / avg)

    @classmethod
    def build(cls, *, docs: list[list[str]]) -> "BM25":
        """Index `docs`, each a list of texts for one owner."""
        terms: dict[str, int] = {}
        term_ids, doc_ids, counts = [], [], []
        length = np.zeros(len(docs), dtype=np.float32)
        for d, texts in enumerate(docs):
            c = Counter(t for text in texts for t in tokens(text))
            length[d] = sum(c.values())
            for t, f in c.items():
                term_ids.append(terms.setdefault(t, len(terms)))
                doc_ids.append(d)
                counts.append(f)
        term_ids = np.array(term_ids, dtype=np.int32)
        order = np.argsort(term_ids, kind="stable")
        df = np.bincount(term_ids, minlength=len(terms))
        n = len(docs)
        avg = float(length.mean()) if n else 1.0
        return cls(terms=terms, ptr=np.concatenate([[0], np.cumsum(df)]).astype(np.int64),
                   owners=np.array(doc_ids, dtype=np.int32)[order],
                   tf=np.array(counts, dtype=np.float32)[order],
                   # The "+1" Lucene variant: never negative, even for a token in most codes.
                   idf=np.log1p((n - df + 0.5) / (df + 0.5)).astype(np.float32),
                   norm=BM25_K1 * (1 - BM25_B + BM25_B * length / max(avg, 1e-9)))

    def scores(self, *, query: str) -> np.ndarray:
        """(n_docs,) float32 BM25 of `query` against every document."""
        out = np.zeros(len(self.norm), dtype=np.float32)
        for t in dict.fromkeys(tokens(query)):
            i = self.terms.get(t)
            if i is None:
                continue
            sl = slice(self.ptr[i], self.ptr[i + 1])
            o, f = self.owners[sl], self.tf[sl]
            out[o] += self.idf[i] * f * (BM25_K1 + 1) / (f + self.norm[o])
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
    supplementary : np.ndarray
        (n_owners,) float32, 1.0 for a code of a supplementary chapter (step 6).
    by_owner, owner_ptr : np.ndarray
        The rows grouped by owner: owner o has rows `by_owner[owner_ptr[o]:owner_ptr[o + 1]]`.
        Step 5 needs every row of a code that the Hamming pass did not keep.
    is_title : np.ndarray
        (n,) bool, True for rows whose kind is "title". Used by `title_only` search.
    bm25_title : BM25
        BM25 built on title rows only, for `title_only` search.
    """

    bits: np.ndarray
    q8: np.ndarray
    row_owner: np.ndarray
    keys: list[str]
    codes: dict[str, int]
    supplementary: np.ndarray = field(repr=False)
    by_owner: np.ndarray = field(repr=False)
    owner_ptr: np.ndarray = field(repr=False)
    bm25: BM25 = field(repr=False)
    is_title: np.ndarray = field(repr=False)
    bm25_title: BM25 = field(repr=False)

    @classmethod
    def build(cls, *, vectors: np.ndarray, rows: list[dict], codes: dict[str, str], dim: int,
              supplementary: set[str] = frozenset()) -> "Index":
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
        supplementary : set[str]
            Owner keys to demote, see `supplementary_keys`.
        """
        bits, q8 = quantize(vectors, dim=dim)
        return cls.from_parts(bits=bits, q8=q8, rows=rows, codes=codes, supplementary=supplementary)

    @classmethod
    def from_parts(cls, *, bits: np.ndarray, q8: np.ndarray, rows: list[dict], codes: dict[str, str],
                   supplementary: set[str] = frozenset()) -> "Index":
        """Assemble an index from already quantised arrays (the service's load path)."""
        keys = list(codes)
        position = {k: i for i, k in enumerate(keys)}
        row_owner = np.array([position[r["owner"]] for r in rows], dtype=np.int32)
        docs: list[list[str]] = [[] for _ in keys]
        docs_title: list[list[str]] = [[] for _ in keys]
        is_title = np.array([r["kind"] == "title" for r in rows], dtype=bool)
        for r in rows:
            docs[position[r["owner"]]].append(r["text"])
            if r["kind"] == "title":
                docs_title[position[r["owner"]]].append(r["text"])
        lookup = {code_key(c): position[k] for k, c in codes.items() if c}
        supp = np.array([k in supplementary for k in keys], dtype=np.float32)
        by_owner = np.argsort(row_owner, kind="stable").astype(np.int32)
        owner_ptr = np.concatenate([[0], np.cumsum(np.bincount(row_owner, minlength=len(keys)))]).astype(np.int64)
        return cls(bits=bits, q8=q8, row_owner=row_owner, keys=keys, codes=lookup, supplementary=supp,
                   by_owner=by_owner, owner_ptr=owner_ptr, bm25=BM25.build(docs=docs),
                   is_title=is_title, bm25_title=BM25.build(docs=docs_title))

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
                             rows=meta["rows"], codes=meta["codes"],
                             supplementary=supplementary_keys(v=meta.get("v", ""), records=meta.get("records", {})))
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
           bm25_weight: float = BM25_WEIGHT, lexical: int = LEXICAL, demote: float = DEMOTE,
           title_only: bool = True) -> list[Hit]:
    """Rank codes for one query. See the module docstring for the steps.

    Parameters
    ----------
    index : Index
        The classification to search.
    qvec : np.ndarray
        (index.dim,) float32 query embedding, L2-normalised at that width.
    query : str
        The raw query text, for the exact-code jump and BM25.
    top_k, shortlist, bm25_weight, lexical, demote
        See the module constants.
    title_only : bool
        Default True, the served default: only rows of kind "title" take part
        in the semantic shortlist and the lexical steps; synonyms, inclusions,
        definitions and exclusions are ignored. Uses `index.is_title` and
        `index.bm25_title`. Pass False for the full mode, where any row can
        raise its code.

    Returns
    -------
    list[Hit]
        Best first. An exact code, if any, comes first whatever its score.
    """
    n = len(index.row_owner)
    qvec = qvec.astype(np.float32)
    qbits = np.packbits(qvec > 0)
    # Hamming distance = popcount(row XOR query); fewer differing signs = closer.
    dist = np.bitwise_count(np.bitwise_xor(index.bits, qbits)).sum(axis=1, dtype=np.int32)
    keep = min(shortlist, n)
    short = np.argpartition(dist, keep - 1)[:keep] if keep < n else np.arange(n)
    if title_only:
        # Drop non-title rows from the shortlist. Filtering after argpartition (not
        # by inflating dist) also covers keep == n, where every row is kept.
        short = short[index.is_title[short]]
    short.sort()  # ascending row order reads the memory-mapped q8 front to back
    cos = (np.asarray(index.q8[short], dtype=np.float32) @ qvec) / 127.0

    # Max-pool per owner: visit rows best first and keep the first row seen per owner.
    order = np.argsort(-cos)
    owners = index.row_owner[short[order]]
    _, first = np.unique(owners, return_index=True)
    first.sort()  # back to best-first order
    best = first[:max(top_k, POOL)]
    cand_owner, cand_cos, cand_row = owners[best], cos[order[best]], short[order[best]]

    # Step 5: the best lexical codes the semantic pass missed, rescored on all their rows.
    bm25 = index.bm25_title if title_only else index.bm25
    lex_all = bm25.scores(query=query) if bm25_weight > 0 or lexical > 0 else np.zeros(len(index.keys))
    if lexical > 0 and lex_all.max(initial=0.0) > 0:
        k = min(lexical, len(lex_all))
        top_lex = np.argpartition(-lex_all, k - 1)[:k]
        extra = np.setdiff1d(top_lex[lex_all[top_lex] > 0], cand_owner)
        if len(extra):
            rows = np.concatenate([index.by_owner[index.owner_ptr[o]:index.owner_ptr[o + 1]] for o in extra])
            if title_only:
                rows = rows[index.is_title[rows]]
            rows.sort()
            rcos = (np.asarray(index.q8[rows], dtype=np.float32) @ qvec) / 127.0
            ro = index.row_owner[rows]
            order = np.argsort(-rcos)
            _, first = np.unique(ro[order], return_index=True)
            cand_owner = np.concatenate([cand_owner, ro[order[first]]])
            cand_cos = np.concatenate([cand_cos, rcos[order[first]]])
            cand_row = np.concatenate([cand_row, rows[order[first]]])

    lex = lex_all[cand_owner]
    top = float(lex.max()) if len(lex) else 0.0
    lex_norm = lex / top if top > 0 else lex
    scores = cand_cos + bm25_weight * lex_norm - demote * index.supplementary[cand_owner]
    hits = [Hit(owner=index.keys[o], score=float(s), cosine=float(c), bm25=float(b), row=int(r))
            for o, s, c, b, r in zip(cand_owner, scores, cand_cos, lex_norm, cand_row)]
    hits.sort(key=lambda h: -h.score)
    hits = hits[:top_k]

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

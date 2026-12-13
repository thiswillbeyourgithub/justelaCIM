# /// script
# requires-python = ">=3.11"
# dependencies = ["click", "loguru", "numpy"]
# ///
"""Build what the search service loads, and the semantic neighbours of every code.

Inputs: `dist/work/<v>.jsonl` (records), `dist/work/rows_<v>.jsonl` (rows) and
`VECTORS/<bake>/<v>.npy (lib/common.py)` (one vector per row). Outputs:

- `dist/index/<v>/` for the service (`server/search.py`), written by
  `ranking.Index.save`: `bits.npy` (1 bit per dim), `q8.npy` (int8, memory
  mapped at runtime) and `index.json` with the rows (owner, via, lang, kind,
  text: what "matched on ..." shows), the code of each owner key and the
  display data of each code (titles, kind, path) so a result list needs no
  other request.
- `dist/work/neighbours.json` for the static code pages, as
  `{"cim10": {"F32.1": {"same": [["F33.1", 0.912], ...], "other": [["<cim11 id>", 0.88], ...]}}}`:
  the `SAME_K` closest codes of the same classification and the `OTHER_K`
  closest of the other one (shown as "suggestion", next to the WHO mapping).

How a code gets one vector for the neighbours: the mean of its own rows (title,
synonyms, definition, both languages), renormalised. The exclusion rows it
receives are left out: they are phrasings OTHER codes use to send readers to
it, often vaguer than its own texts. Only categories are compared: a block
or a chapter is too broad to be anyone's neighbour. A code's own ancestors and
descendants are skipped, the tree already shows them::

    F32.1 "Épisode dépressif moyen"
      same:  F33.1 Trouble dépressif récurrent, épisode actuel moyen  (not F32, F32.0: tree)
      other: 6A70.1 Épisode dépressif unique, modéré...

Usage::

    uv run scripts/build_index.py              # 1024 dims, bake "main"
    uv run scripts/build_index.py --dim 512

Written by Claude Code (Opus 5.5).
"""

from __future__ import annotations

import sys
from pathlib import Path

import click
import numpy as np
from loguru import logger

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lib.common import DIST, VECTORS, VERSIONS, WORK, read_jsonl, write_json  # noqa: E402
from ranking import Index  # noqa: E402  (on sys.path through lib.common)

INDEX_DIR = DIST / "index"
NEIGHBOURS = WORK / "neighbours.json"
# Served index width, until eval.py shows a narrower one loses nothing.
DIM = 1024
SAME_K = 10
OTHER_K = 5
# Neighbour scoring is a dense (codes x codes) product, done this many rows at a
# time so the peak stays near CHUNK * n_codes * 4 bytes (2048 * 35k * 4 = 290 MB).
CHUNK = 2048
# Row fields the service sends back for "matched on ...": the context and the
# row number are bake details the visitor never sees.
SERVED_ROW_FIELDS = ("owner", "via", "lang", "kind", "text")


def key_of(record: dict) -> str:
    """Owner key of a record: the WHO linearization id for cim11, the code for cim10."""
    return record["id"] if record["v"] == "cim11" else record["code"]


def code_vectors(*, rows: list[dict], vectors: np.ndarray, keys: list[str]) -> np.ndarray:
    """One unit vector per key: the mean of the key's own rows (see the module docstring).

    Returns
    -------
    np.ndarray
        (len(keys), dim) float32; all-zero for a key without rows.
    """
    position = {k: i for i, k in enumerate(keys)}
    sums = np.zeros((len(keys), vectors.shape[1]), dtype=np.float32)
    for i, r in enumerate(rows):
        if r["via"] is None and r["owner"] in position:
            sums[position[r["owner"]]] += vectors[i]
    return sums / np.maximum(np.linalg.norm(sums, axis=1, keepdims=True), 1e-12)


def nearest(*, queries: np.ndarray, pool: np.ndarray, k: int, skip: list[set[int]] | None = None) -> list[list[tuple[int, float]]]:
    """For each query vector, the `k` best pool indices by cosine, skipping `skip[i]`.

    Parameters
    ----------
    queries, pool : np.ndarray
        Unit vectors, (n, d) and (m, d).
    k : int
        Neighbours kept per query.
    skip : list[set[int]] or None
        Per query, pool indices never returned (itself, its ancestors and descendants).
    """
    out: list[list[tuple[int, float]]] = []
    margin = k + max((len(s) for s in skip), default=0) if skip else k
    for start in range(0, len(queries), CHUNK):
        sims = queries[start:start + CHUNK] @ pool.T
        take = min(margin, pool.shape[0])
        top = np.argpartition(-sims, take - 1, axis=1)[:, :take]
        for j, cand in enumerate(top):
            cand = cand[np.argsort(-sims[j, cand])]
            banned = skip[start + j] if skip else set()
            out.append([(int(c), round(float(sims[j, c]), 3)) for c in cand if c not in banned][:k])
    return out


def load_version(*, v: str, bake: str) -> tuple[list[dict], list[dict], np.ndarray] | None:
    """Records, rows and vectors of one classification, or None if a piece is missing."""
    paths = [WORK / f"{v}.jsonl", WORK / f"rows_{v}.jsonl", VECTORS / bake / f"{v}.npy"]
    if missing := [p for p in paths if not p.exists()]:
        logger.warning(f"{v}: missing {', '.join(str(p) for p in missing)}, skipped")
        return None
    records, rows = list(read_jsonl(paths[0])), list(read_jsonl(paths[1]))
    vectors = np.load(paths[2])
    if len(vectors) != len(rows):
        raise click.ClickException(f"{v}: {len(vectors)} vectors for {len(rows)} rows, re-run embed.py")
    return records, rows, vectors


@click.command()
@click.option("--bake", default="main", show_default=True, help="Bake name under data/vectors/bakes_ignore_backups/.")
@click.option("--dim", default=DIM, show_default=True, help="Served index width (MRL cut).")
def main(*, bake: str, dim: int) -> None:
    """Write dist/index/<v>/ and dist/work/neighbours.json."""
    loaded = {v: data for v in VERSIONS if (data := load_version(v=v, bake=bake))}
    categories: dict[str, tuple[list[str], np.ndarray, list[dict]]] = {}

    for v, (records, rows, vectors) in loaded.items():
        codes = {key_of(r): r["code"] for r in records}
        extra = {"v": v, "dim": dim, "bake": bake,
                 "records": {key_of(r): {"code": r["code"], "kind": r["kind"], "title": r["title"],
                                         "path": r["path"]} for r in records}}
        served = [{f: r[f] for f in SERVED_ROW_FIELDS} for r in rows]
        Index.build(vectors=vectors, rows=rows, codes=codes, dim=dim).save(
            out_dir=INDEX_DIR / v, rows=served, codes=codes, extra=extra)
        logger.info(f"{v}: index of {len(rows)} rows, {len(codes)} codes, {dim} dims -> {INDEX_DIR / v}")
        cats = [r for r in records if r["kind"] == "category"]
        keys = [key_of(r) for r in cats]
        categories[v] = (keys, code_vectors(rows=rows, vectors=vectors, keys=keys), cats)

    result: dict[str, dict] = {}
    for v, (keys, vecs, cats) in categories.items():
        position = {k: i for i, k in enumerate(keys)}
        # Ancestors and descendants, as positions among the categories.
        family: list[set[int]] = [{i} | {position[a] for a in c["path"] if a in position} for i, c in enumerate(cats)]
        for i, c in enumerate(cats):
            for a in c["path"]:
                if a in position:
                    family[position[a]].add(i)
        same = nearest(queries=vecs, pool=vecs, k=SAME_K, skip=family)
        result[v] = {k: {"same": [[keys[j], s] for j, s in same[i]]} for i, k in enumerate(keys)}
        other = next((o for o in categories if o != v), None)
        if other:
            o_keys, o_vecs, _ = categories[other]
            for i, picks in enumerate(nearest(queries=vecs, pool=o_vecs, k=OTHER_K)):
                result[v][keys[i]]["other"] = [[o_keys[j], s] for j, s in picks]
        logger.info(f"{v}: neighbours of {len(keys)} categories" + ("" if other else " (no other classification yet)"))
    write_json(NEIGHBOURS, result)


if __name__ == "__main__":
    main()

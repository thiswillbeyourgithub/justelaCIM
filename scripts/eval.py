# /// script
# requires-python = ">=3.11"
# dependencies = ["click", "loguru", "numpy", "onnxruntime", "tokenizers", "snowballstemmer"]
# ///
"""Measure the search on hand-written queries: recall@1/5/10 and MRR.

Every query of `eval/queries.jsonl` names the classification it targets and the
codes that count as a correct answer, any one of them being enough::

    {"q": "crises d'angoisse soudaines avec palpitations", "v": "cim10", "expect": ["F41.0"]}

The ranking is `server/ranking.py`'s `search`, the very function the service
runs, on an index built in memory from the baked vectors. Queries are embedded
the way the VPS embeds them: the shared encoder, int8 weights, on the CPU,
"Query: " prefix. Each query is embedded once at full width and cut per tested
width (MRL), so a sweep over widths and BM25 weights costs one forward pass per
query.

Output, one line per (classification, width, BM25 weight, demotion, lexical candidates, mode)::

    cim10  dim 1024  bm25 0.10  demote 0.10  lexical  50  mode titles   R@1 0.62  R@5 0.85  R@10 0.90  MRR 0.72  (n=40)

The default mode is "titles" (title_only=True), what the service serves;
`--full` measures the full mode where synonyms, inclusions and definitions
also raise their code.

A hit counts at rank r when the first expected code, or one of its descendants,
appears at position r of the ranked codes: expecting "6A70" accepts "6A70.1",
so a query file need not list every subcode (and expecting "F32.1" still
refuses "F32"). `--misses` lists, for the first configuration, the queries whose
expected codes are not in the top 10 and what came first instead.

Usage::

    uv run scripts/eval.py
    uv run scripts/eval.py --dims 1024,512,256 --bm25 0,0.05,0.1,0.2 --misses
    uv run scripts/eval.py --dims 1024 --demote 0,0.05,0.1 --lexical 0,50
    uv run scripts/eval.py --full   # the old full mode, for comparison

Written by Claude Code (Opus 5.5).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import click
import numpy as np
from loguru import logger

sys.path.insert(0, str(Path(__file__).resolve().parent))
from embed import ONNX_EMBED, load_sibling  # noqa: E402
from lib.common import ROOT, VECTORS, VERSIONS, WORK, key_of, read_jsonl  # noqa: E402
from ranking import DEMOTE, LEXICAL, Index, search, supplementary_keys  # noqa: E402  (on sys.path through lib.common)

QUERIES = ROOT / "eval" / "queries.jsonl"


def rank_of(*, owners: list[str], expect: set[str]) -> int | None:
    """1-based position of the first expected owner key, or None if absent."""
    return next((i for i, o in enumerate(owners, 1) if o in expect), None)


def metrics(ranks: list[int | None]) -> dict[str, float]:
    """Recall@1/5/10 and MRR (a miss counts 0) over a list of ranks."""
    n = max(len(ranks), 1)
    out = {f"R@{k}": sum(r is not None and r <= k for r in ranks) / n for k in (1, 5, 10)}
    out["MRR"] = sum(1 / r for r in ranks if r) / n
    return out


def cut(vec: np.ndarray, dim: int) -> np.ndarray:
    """MRL: keep the first `dim` components and renormalise (as onnx_embed's encode_query does)."""
    v = vec[:dim].astype(np.float32)
    return v / max(float(np.linalg.norm(v)), 1e-12)


@click.command()
@click.option("--name", default="main", show_default=True, help="Bake name under data/vectors/bakes_ignore_backups/.")
@click.option("--dims", default="1024,512,256", show_default=True, help="Index widths to compare.")
@click.option("--bm25", "bm25_weights", default="0,0.05,0.1,0.2,0.3", show_default=True,
              help="BM25 weights to compare.")
@click.option("--demote", "demotes", default=str(DEMOTE), show_default=True,
              help="Supplementary-chapter demotions to compare (ranking.py step 6).")
@click.option("--lexical", "lexicals", default=str(LEXICAL), show_default=True,
              help="Numbers of whole-classification BM25 candidates to compare (ranking.py step 5).")
@click.option("--misses", is_flag=True, help="List the queries missed in the top 10 for the first configuration.")
@click.option("--full", is_flag=True, help="Full mode: rank all rows (synonyms, inclusions, definitions), not just titles. Default measures the served titles-only mode.")
@click.option("--onnx-embed", "onnx_embed_path", type=click.Path(path_type=Path), default=ONNX_EMBED,
              show_default=True)
@click.option("--threads", default=-1, show_default=True)
def main(*, name: str, dims: str, bm25_weights: str, demotes: str, lexicals: str, misses: bool, full: bool, onnx_embed_path: Path, threads: int) -> None:
    """Print recall and MRR per classification, width and BM25 weight."""
    queries = list(read_jsonl(QUERIES))
    onnx_embed = load_sibling(onnx_embed_path)
    encoder = onnx_embed.Encoder(intra_threads=threads, out_dim=0)  # int8 weights, CPU: as served
    logger.info(f"embedding {len(queries)} queries")
    qvecs = [encoder.encode_query(q["q"], dim=0) for q in queries]
    dim_list = [int(d) for d in dims.split(",")]
    weight_list = [float(w) for w in bm25_weights.split(",")]
    demote_list = [float(d) for d in demotes.split(",")]
    lexical_list = [int(n) for n in lexicals.split(",")]

    for v in VERSIONS:
        todo = [(q, vec) for q, vec in zip(queries, qvecs) if q["v"] == v]
        vec_path = VECTORS / name / f"{v}.npy"
        if not todo or not vec_path.exists():
            logger.warning(f"{v}: {len(todo)} queries, vectors {'found' if vec_path.exists() else 'missing'}, skipped")
            continue
        records = list(read_jsonl(WORK / f"{v}.jsonl"))
        codes = {key_of(r): r["code"] for r in records}
        by_code = {r["code"]: key_of(r) for r in records if r["code"]}
        titles = {key_of(r): r["title"]["fr"] or r["title"]["en"] for r in records}
        # Each key's ancestors, to accept descendants of an expected code (see the docstring).
        ancestors = {key_of(r): set(r["path"]) for r in records}
        supplementary = supplementary_keys(v=v, records={key_of(r): r for r in records})
        rows = list(read_jsonl(WORK / f"rows_{v}.jsonl"))
        vectors = np.load(vec_path, mmap_mode="r")
        if len(vectors) != len(rows):
            raise click.ClickException(f"{v}: {len(vectors)} vectors for {len(rows)} rows, re-run embed.py")
        for q in (q for q, _ in todo):
            unknown = [c for c in q["expect"] if c not in by_code]
            if unknown:
                logger.warning(f"{v}: {q['q']!r} expects unknown codes {unknown}")

        first = True
        for dim in dim_list:
            index = Index.build(vectors=vectors, rows=rows, codes=codes, dim=dim, supplementary=supplementary)
            for w, dem, lx in ((w, d, x) for w in weight_list for d in demote_list for x in lexical_list):
                ranks, missed = [], []
                for q, vec in todo:
                    hits = search(index=index, qvec=cut(vec, dim), query=q["q"], bm25_weight=w, demote=dem,
                                  lexical=lx, title_only=not full)
                    want = {by_code.get(c) for c in q["expect"]}
                    accepted = {o for o in (h.owner for h in hits) if o in want or ancestors[o] & want}
                    r = rank_of(owners=[h.owner for h in hits], expect=accepted)
                    ranks.append(r)
                    if r is None or r > 10:
                        missed.append((q, hits[:3]))
                m = metrics(ranks)
                mode = "full" if full else "titles"
                print(f"{v}  dim {dim:4d}  bm25 {w:.2f}  demote {dem:.2f}  lexical {lx:3d}  mode {mode:6s} " + "  ".join(f"{k} {x:.2f}" for k, x in m.items())
                      + f"  (n={len(ranks)})")
                if misses and first:
                    for q, top in missed:
                        got = "; ".join(f"{codes[h.owner] or h.owner} {titles[h.owner][:40]}" for h in top)
                        print(f"    MISS {q['q']!r} (want {q['expect'][:3]}) got: {got}")
                first = False


if __name__ == "__main__":
    main()

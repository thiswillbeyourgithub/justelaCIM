# /// script
# requires-python = ">=3.11"
# dependencies = ["click", "loguru", "numpy", "onnxruntime-gpu", "tokenizers"]
# ///
# onnxruntime-gpu rather than the CPU-only onnxruntime the VPS runs: this is the
# offline bake on the author's machine (RTX 3090 Ti), and the GPU wheel still runs
# CPU-only when no CUDA provider registers. CUDA 12 + cuDNN 9 come as wheels for
# the run, not as dependencies, so a CPU run does not pull 1.5 GB:
#
#   uv run --with nvidia-cudnn-cu12 --with nvidia-cublas-cu12 \
#          --with nvidia-cuda-runtime-cu12 --with nvidia-cufft-cu12 \
#          --with nvidia-curand-cu12 scripts/embed.py --gpu --weights model.onnx
#
# `--weights model.onnx` is the fp32 graph that
# `../justelesRCP/scripts/download-model.sh --keep-fp32` leaves on disk. The int8
# graph the VPS uses for queries has no CUDA kernels for its quantised operators,
# so on a GPU it splits into hundreds of CPU/GPU partitions and runs no faster
# than the CPU (measured in ../justelesdocs/scripts/embed.py). The siblings
# measured that fp32-baked passages against int8 queries change nothing a
# retrieval eval can resolve; `eval.py` re-checks it on this corpus.
"""Embed every row of `dist/work/rows_<v>.jsonl` with the shared encoder.

The encoder is not reimplemented: `../justelesRCP/src/onnx_embed.py` is loaded
by path, the very module the VPS embed service runs, so passage vectors here and
query vectors there share the tokenizer, pooling, prefixes and weights recipe. A
local copy would drift silently (a pooling mismatch crashes nothing, results just
get worse).

Output, per classification, in `data/vectors/bakes_ignore_backups/<name>/` (`VECTORS` in lib/common.py):

- `<v>.npy`: float16 matrix (n_rows, 1024), L2-normalised, row i = row i of
  `rows_<v>.jsonl`. Full model width on purpose: jina v5 is Matryoshka trained,
  so `eval.py` can compare 1024/512/256 dims by slicing, from one bake. float16
  halves the file for a loss far below what int8 shipping loses anyway.
- `<v>.json`: what was baked (model, weights, prefix, digest of the texts).

A classification whose digest is unchanged is skipped, so re-running after
touching only CIM-11 re-embeds only CIM-11. The digest covers the model, the
weights file, the passage prefix and every embedded string: anything that
changes what a vector means.

Usage::

    uv run scripts/embed.py                       # CPU, int8 (slow, a few hours)
    uv run --with nvidia-... scripts/embed.py --gpu --weights model.onnx

Written by Claude Code (Opus 5.5).
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
import time
from pathlib import Path
from types import ModuleType

import click
import numpy as np
from loguru import logger

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lib.common import ROOT, VECTORS, VERSIONS, WORK, read_jsonl  # noqa: E402
from rows import embed_text  # noqa: E402

ONNX_EMBED = ROOT.parent / "justelesRCP" / "src" / "onnx_embed.py"
# Texts are handed to the encoder this many at a time, only so that progress can
# be logged and a Ctrl-C loses little; the encoder sorts and batches inside.
CHUNK = 8192


def load_sibling(path: Path) -> ModuleType:
    """Import `onnx_embed.py` from the justelesRCP checkout by explicit path.

    Registered in `sys.modules` before running it, because class creation in a
    module can look the module up there.
    """
    if not path.is_file():
        raise click.ClickException(f"{path} not found: clone justelesRCP next to this repo or pass --onnx-embed")
    spec = importlib.util.spec_from_file_location("onnx_embed", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules["onnx_embed"] = module
    spec.loader.exec_module(module)
    return module


def bake_digest(*, model: str, weights: str, prefix: str, texts: list[str]) -> str:
    """Hash everything that decides what the vectors mean (see the module docstring)."""
    h = hashlib.sha256(json.dumps({"model": model, "weights": weights, "prefix": prefix}).encode())
    for text in texts:
        h.update(text.encode("utf-8"))
        h.update(b"\0")  # separator, so ["ab", "c"] and ["a", "bc"] differ
    return h.hexdigest()


def embed_unique(*, encoder, texts: list[str], batch_size: int) -> np.ndarray:
    """Embed `texts`, computing each distinct string once, and return float16 vectors in order.

    Identical strings are common: an exclusion such as "trouble (de) : adaptation"
    can appear under several codes and points to one target, and each copy is its
    own row (its `via` differs) with the same text.
    """
    unique = list(dict.fromkeys(texts))
    # Sorting by length across chunks keeps each chunk's padding low; the encoder
    # sorts within a chunk too, but cannot regroup across calls.
    order = sorted(range(len(unique)), key=lambda i: len(unique[i]))
    vectors = np.zeros((len(unique), encoder.full_dim or 1024), dtype=np.float16)
    started = time.perf_counter()
    for start in range(0, len(order), CHUNK):
        idx = order[start:start + CHUNK]
        out = encoder.encode([unique[i] for i in idx], prefix=encoder.passage_prefix,
                             batch_size=batch_size, width=0)
        if out.shape[1] != vectors.shape[1]:  # first call taught the encoder its real width
            vectors = np.zeros((len(unique), out.shape[1]), dtype=np.float16)
            if start:
                raise RuntimeError("encoder width changed mid-bake")
        vectors[idx] = out.astype(np.float16)
        done = min(start + CHUNK, len(order))
        rate = done / (time.perf_counter() - started)
        logger.info(f"{done}/{len(order)} texts, {rate:.0f}/s, about {(len(order) - done) / rate / 60:.1f} min left")
    position = {text: i for i, text in enumerate(unique)}
    return vectors[[position[t] for t in texts]]


@click.command()
@click.option("--onnx-embed", "onnx_embed_path", type=click.Path(path_type=Path), default=ONNX_EMBED,
              show_default=True, help="The shared encoder module in the justelesRCP checkout.")
@click.option("--model-dir", type=click.Path(path_type=Path), default=None,
              help="Model files (default: the sibling's models/<RUNTIME_MODEL>).")
@click.option("--weights", default="", help="ONNX file under <model-dir>/onnx/ instead of the int8 default "
              "(model.onnx for a GPU bake).")
@click.option("--gpu/--no-gpu", default=False, show_default=True)
@click.option("--batch-size", default=64, show_default=True)
@click.option("--threads", default=-1, show_default=True, help="CPU intra-op threads (-1 = all cores).")
@click.option("--name", default="main", show_default=True, help="Bake name, i.e. the subdirectory of data/vectors/bakes_ignore_backups/.")
@click.option("--force", is_flag=True, help="Re-embed even when the digest is unchanged.")
def main(*, onnx_embed_path: Path, model_dir: Path | None, weights: str, gpu: bool, batch_size: int,
         threads: int, name: str, force: bool) -> None:
    """Bake VECTORS/<name>/<v>.npy for both classifications."""
    onnx_embed = load_sibling(onnx_embed_path)
    model = onnx_embed.RUNTIME_MODEL
    prefix = onnx_embed._profile(model)["passage"]
    out_dir = VECTORS / name

    todo = {}
    for v in VERSIONS:
        rows_path = WORK / f"rows_{v}.jsonl"
        if not rows_path.exists():
            # Lets one classification be baked while the other is still being
            # fetched; build_index.py refuses to run without both anyway.
            logger.warning(f"{v}: {rows_path} missing (run rows.py), skipped")
            continue
        texts = [embed_text(r) for r in read_jsonl(rows_path)]
        digest = bake_digest(model=model, weights=weights or "default", prefix=prefix, texts=texts)
        meta_path = out_dir / f"{v}.json"
        if not force and meta_path.exists() and json.loads(meta_path.read_text())["digest"] == digest:
            logger.info(f"{v}: {len(texts)} rows, unchanged, skipped")
            continue
        todo[v] = (texts, digest)
    if not todo:
        return

    if gpu:
        # Must run before onnxruntime probes CUDA; may re-execute this process
        # with LD_LIBRARY_PATH set so the cuDNN wheel is found.
        onnx_embed.ensure_cudnn_visible(log=logger.info)
        onnx_embed.preload_cuda_libs(log=logger.debug)
    providers, available = onnx_embed.select_providers(gpu)
    if gpu and providers[0] == "CPUExecutionProvider":
        logger.warning(f"no GPU provider registered (available: {available}), running on CPU")
    if gpu and not weights:
        logger.warning("--gpu with the int8 weights buys almost nothing; add --weights model.onnx")
    encoder = onnx_embed.Encoder(
        model_dir=model_dir or onnx_embed.DEFAULT_MODEL_DIR, model_name=model, intra_threads=threads,
        providers=providers, out_dim=0, weights=weights or None, passage_batch_size=batch_size,
    )
    logger.info(f"encoder {model} ({weights or 'int8'}), providers {encoder.session.get_providers()}")

    out_dir.mkdir(parents=True, exist_ok=True)
    for v, (texts, digest) in todo.items():
        logger.info(f"{v}: embedding {len(texts)} rows")
        vectors = embed_unique(encoder=encoder, texts=texts, batch_size=batch_size)
        # Vectors first, meta last: a crash in between leaves a stale meta whose
        # digest does not match, so the next run redoes the work.
        tmp = out_dir / f"{v}.tmp.npy"
        np.save(tmp, vectors)
        tmp.replace(out_dir / f"{v}.npy")
        meta = {"model": model, "weights": weights or "default", "prefix": prefix, "digest": digest,
                "rows": len(texts), "dim": int(vectors.shape[1]), "dtype": "float16"}
        (out_dir / f"{v}.json").write_text(json.dumps(meta, indent=1))
        logger.info(f"{v}: wrote {vectors.shape} to {out_dir / f'{v}.npy'}")


if __name__ == "__main__":
    main()

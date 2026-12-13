# /// script
# requires-python = ">=3.11"
# dependencies = ["click", "loguru"]
# ///
"""Download a WHO classification tree (ICD-10 or ICD-11 MMS) through the WHO ICD API.

One script for both, since the API walks them the same way: start at the
release root, fetch each entity, queue its children.

    release root  ->  chapters  ->  blocks  ->  categories  ->  subcategories
    ICD-10 2019:   /icd/release/10/2019  /F    /F30-F39  /F32  /F32.0
    ICD-11 MMS:    /icd/release/11/2026-01/mms  /334423054 (chapter 06)  ...  /578635574 (6A70)

What each dump is for:

- `icd10 --lang en` (about 12 600 entities, ~3 min): the English titles and
  notes of CIM-10. Only the online API has them (the WHO container serves ICD-11
  only, and ICD-10 English is not a free bulk file). The French side of CIM-10
  comes from the ATIH instead (fetch_cim10_fr.py).
- `icd11 --lang fr` and `icd11 --lang en` (about 37 000 entities each with the
  extension codes of chapter X, ~10 min each online): all of CIM-11, with index
  terms, inclusions, exclusions (with the code they point to) and the
  postcoordination axes.

Every answer is appended at once to `data/raw/who/<tree>_<release>_<lang>.jsonl`,
one JSON object per line:

    {"uri": "http://id.who.int/icd/release/10/2019/F32",
     "data": {"code": "F32", "title": {"@value": "Depressive episode"},
              "child": [".../F32.0", ...], "inclusion": [...], ...}}

The walk is resumable: on restart, entities already in the file are not fetched
again, and their children are queued if missing. So a crash or Ctrl-C only costs
the requests in flight.

Server: the online API (https://id.who.int) by default, which needs
ICD_CLIENT_ID and ICD_CLIENT_SECRET in the environment or in the repo's root
`.env` (gitignored, never logged). For ICD-11, `--local` uses the WHO container
started by `scripts/run_icd_api.sh` instead (no credentials, no rate limit, but
a sudo docker run and a 2 GB image).

Usage::

    uv run scripts/fetch_who.py icd10 --lang en
    uv run scripts/fetch_who.py icd11 --lang fr
    uv run scripts/fetch_who.py icd11 --lang en --local
    uv run scripts/fetch_who.py icd11 --lang fr --restart   # throw the dump away first

Written by Claude Code (Opus 5.5).
"""

from __future__ import annotations

import json
import sys
import threading
import urllib.error
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from pathlib import Path

import click
from loguru import logger

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lib.common import RAW, load_dotenv  # noqa: E402
from lib.who_api import ONLINE_BASE, WhoApi  # noqa: E402

# The release each tree is fetched in. The site shows the latest edition only:
# bump ICD-11 here once a year (the WHO publishes in January). ICD-10 2019 is the
# last ICD-10 release of the WHO.
RELEASES = {"icd10": "2019", "icd11": "2026-01"}
LOCAL_BASE = "http://127.0.0.1:8382"  # run_icd_api.sh, ICD_API_PORT


def root_uri(*, tree: str, release: str) -> str:
    """The release root entity, from which the walk starts."""
    if tree == "icd10":
        return f"http://id.who.int/icd/release/10/{release}"
    return f"http://id.who.int/icd/release/11/{release}/mms"


def dump_path(*, tree: str, lang: str, release: str | None = None) -> Path:
    """Where the dump of a tree goes, e.g. data/raw/who/icd11_2026-01_fr.jsonl.

    The normalizers call this too, so the file name is defined once.
    """
    return RAW / "who" / f"{tree}_{release or RELEASES[tree]}_{lang}.jsonl"


def load_done(path: Path) -> dict[str, dict]:
    """Read what a previous run already fetched.

    A line cut in half by a crash is skipped (and will be fetched again), which is
    why the file is appended line by line and never rewritten.

    Returns
    -------
    dict[str, dict]
        Entity URI -> the API's JSON for it.
    """
    done: dict[str, dict] = {}
    if not path.exists():
        return done
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            done[rec["uri"]] = rec["data"]
    return done


@click.command()
@click.argument("tree", type=click.Choice(sorted(RELEASES)))
@click.option("--lang", type=click.Choice(["en", "fr"]), required=True, help="Language of the labels.")
@click.option("--release", default=None, help="Release to fetch instead of the default one (see RELEASES).")
@click.option("--local", is_flag=True, help="Use the local WHO container (ICD-11 only) instead of the online API.")
@click.option("--local-base", default=LOCAL_BASE, show_default=True, help="URL of the local container.")
@click.option("--threads", default=6, show_default=True, help="Parallel requests. Keep it small, it is a shared public API.")
@click.option("--restart", is_flag=True, help="Delete the previous dump and fetch everything again.")
def main(*, tree: str, lang: str, release: str | None, local: bool, local_base: str, threads: int, restart: bool) -> None:
    """Walk TREE (icd10 or icd11) from its release root and dump every entity."""
    if local and tree == "icd10":
        raise click.UsageError("the WHO container does not serve ICD-10, drop --local")
    release = release or RELEASES[tree]
    root = root_uri(tree=tree, release=release)
    out = dump_path(tree=tree, lang=lang, release=release)
    load_dotenv()
    out.parent.mkdir(parents=True, exist_ok=True)
    if restart and out.exists():
        out.unlink()

    done = load_done(out)
    logger.info(f"{len(done)} entities already in {out.relative_to(RAW.parent.parent)}")

    # The frontier: every URI we know of and have not fetched. Children of the
    # entities already done are added here, so a resumed run continues the walk
    # exactly where it stopped.
    todo: list[str] = [] if root in done else [root]
    for data in done.values():
        todo.extend(c for c in data.get("child", []) if c not in done)
    seen = set(done) | set(todo)

    api = WhoApi(base=local_base, use_token=False) if local else WhoApi(base=ONLINE_BASE, use_token=True)
    write_lock = threading.Lock()
    missing: list[str] = []

    def fetch(uri: str) -> dict | None:
        """Fetch one entity and append it to the dump. None when the API says 404."""
        try:
            data = api.get(uri, lang=lang)
        except urllib.error.HTTPError as err:
            if err.code == 404:
                return None
            raise
        line = json.dumps({"uri": uri, "data": data}, ensure_ascii=False)
        with write_lock, out.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
        return data

    fetched = 0
    with ThreadPoolExecutor(max_workers=threads) as pool:
        running: dict[Future, str] = {}
        while todo or running:
            # Keep at most 4x threads requests queued, so the frontier list
            # (not the executor) holds the backlog and memory stays flat.
            while todo and len(running) < threads * 4:
                uri = todo.pop()
                running[pool.submit(fetch, uri)] = uri
            finished, _ = wait(running, return_when=FIRST_COMPLETED)
            for fut in finished:
                uri = running.pop(fut)
                data = fut.result()  # re-raises after the client's own retries
                if data is None:
                    missing.append(uri)
                    continue
                fetched += 1
                for child in data.get("child", []):
                    if child not in seen:
                        seen.add(child)
                        todo.append(child)
                if fetched % 500 == 0:
                    logger.info(f"{fetched} fetched this run, {len(todo) + len(running)} queued")

    total = len(load_done(out))
    logger.info(f"done: {fetched} fetched this run, {total} entities in the dump")
    if missing:
        logger.warning(f"{len(missing)} children answered 404, e.g. {missing[:5]}")


if __name__ == "__main__":
    main()

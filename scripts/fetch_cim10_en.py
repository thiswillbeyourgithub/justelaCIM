# /// script
# requires-python = ">=3.11"
# dependencies = ["click", "loguru"]
# ///
"""Download WHO ICD-10 (2019, English) from the online WHO ICD API.

Why the online API: the WHO docker image only serves ICD-11, and ICD-10 English
is not published as a free bulk file, so the English titles and notes of
CIM-10 come from walking the API tree, one entity per request:

    release root  ->  22 chapters  ->  blocks  ->  categories  ->  subcategories
    /icd/release/10/2019             /A00-B99   /A00-A09    /A00        /A00.0

That is about 12 000 requests. They run on a few threads and every answer is
appended at once to `data/raw/who/icd10_2019_en.jsonl`, one JSON object per line:

    {"uri": "http://id.who.int/icd/release/10/2019/F32",
     "data": {"code": "F32", "title": {"@value": "Depressive episode"},
              "child": [".../F32.0", ...], "inclusion": [...], ...}}

The walk is resumable: on restart, entities already in the file are not fetched
again, and their children are queued if missing. So a crash or Ctrl-C only costs
the requests in flight.

Credentials: ICD_CLIENT_ID and ICD_CLIENT_SECRET, read from the environment or
the repo's root `.env` (gitignored). They are never logged.

Usage::

    uv run scripts/fetch_cim10_en.py            # resume or start
    uv run scripts/fetch_cim10_en.py --restart  # throw the file away first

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

RELEASE = "2019"
ROOT_URI = f"http://id.who.int/icd/release/10/{RELEASE}"
OUT = RAW / "who" / f"icd10_{RELEASE}_en.jsonl"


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
@click.option("--threads", default=6, show_default=True, help="Parallel requests. Keep it small, it is a shared public API.")
@click.option("--restart", is_flag=True, help="Delete the previous dump and fetch everything again.")
def main(*, threads: int, restart: bool) -> None:
    """Walk ICD-10 2019 EN from the release root and dump every entity."""
    load_dotenv()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    if restart and OUT.exists():
        OUT.unlink()

    done = load_done(OUT)
    logger.info(f"{len(done)} entities already in {OUT.relative_to(RAW.parent.parent)}")

    # The frontier: every URI we know of and have not fetched. Children of the
    # entities already done are added here, so a resumed run continues the walk
    # exactly where it stopped.
    todo: list[str] = [] if ROOT_URI in done else [ROOT_URI]
    for data in done.values():
        todo.extend(c for c in data.get("child", []) if c not in done)
    seen = set(done) | set(todo)

    api = WhoApi(base=ONLINE_BASE, use_token=True)
    write_lock = threading.Lock()
    missing: list[str] = []

    def fetch(uri: str) -> dict | None:
        """Fetch one entity and append it to the dump. None when the API says 404."""
        try:
            data = api.get(uri, lang="en")
        except urllib.error.HTTPError as err:
            if err.code == 404:
                return None
            raise
        line = json.dumps({"uri": uri, "data": data}, ensure_ascii=False)
        with write_lock, OUT.open("a", encoding="utf-8") as fh:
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

    total = len(load_done(OUT))
    logger.info(f"done: {fetched} fetched this run, {total} entities in the dump")
    if missing:
        logger.warning(f"{len(missing)} children answered 404, e.g. {missing[:5]}")


if __name__ == "__main__":
    main()

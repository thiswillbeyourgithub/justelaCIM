"""Paths and small helpers shared by every build script.

The build scripts are PEP 723 scripts run with `uv run scripts/<name>.py`. They
import this module by putting `scripts/` on `sys.path` (see the two lines at the
top of each script), which keeps them runnable without a package or an install.

Directory layout, defined here once so no script hardcodes a path:

- `data/raw/`     downloads (ATIH ClaML, WHO API dumps). Re-fetchable, gitignored.
- `dist/work/`    normalized records and embeddable rows. Cheap to rebuild, gitignored.
- `data/vectors/bakes_ignore_backups/` the baked embeddings (`VECTORS`). Expensive
                  (GPU), kept out of `dist/` so that wiping `dist/` never costs a
                  re-bake. Gitignored, and the `ignore_backups` folder name keeps
                  these hundreds of reproducible megabytes out of the restic and
                  Syncthing copies of the repo.
- `dist/index/`   what the search service loads. `dist/www/` the static site.

Written by Claude Code (Opus 5.5).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import urllib.request
import zipfile
from pathlib import Path
from typing import Iterable, Iterator

ROOT = Path(__file__).resolve().parents[2]
# `fold` is defined once, in the search service's `server/text.py`, because the
# service container ships `server/` only; the build scripts reuse it from there so
# the index and the queries are folded by the very same function.
sys.path.insert(0, str(ROOT / "server"))
from text import fold  # noqa: E402,F401  (re-exported for the build scripts)

RAW = ROOT / "data" / "raw"
WORK = ROOT / "dist" / "work"
VECTORS = ROOT / "data" / "vectors" / "bakes_ignore_backups"
DIST = ROOT / "dist"

# The two classifications. The short ids are used in URLs (/cim10/F32), file names
# and the API, so they are ASCII and lowercase on purpose.
VERSIONS = ("cim10", "cim11")
LANGS = ("fr", "en")


def key_of(record: dict) -> str:
    """Owner key of a record: the WHO linearization id for cim11, the code for cim10.

    It is what rows, vectors, the index and maps.json are keyed by. CIM-11 needs
    the id because 1360 blocks and 159 windows have no code, and the residual
    categories have ids like "578635574/other" (6A70.Y).
    """
    return record["id"] if record["v"] == "cim11" else record["code"]


def slug(record: dict) -> str:
    """The page name of a record, as in /cim10/<slug> and /cim11/<slug>.

    The code when there is one ("F32.1", "6A70.Y", "F30-F39"), so URLs are what
    a coder would type. A codeless CIM-11 block uses its WHO block id
    ("BlockL1-1A0"), and anything else its linearization id with "/" turned
    into "-" ("508325484"), which never collides with a code: codes hold a
    letter in second or third position, ids are digits only.
    """
    if record["code"]:
        return record["code"]
    return record.get("block_id") or record["id"].replace("/", "-")


def squash_spaces(text: str) -> str:
    """Collapse every run of whitespace (CRLF from the ClaML included) to one space."""
    return re.sub(r"\s+", " ", text).strip()


def write_jsonl(path: Path, records: Iterable[dict]) -> int:
    """Write records as JSON lines, atomically.

    The file is written next to its destination and renamed, so a crash or a
    Ctrl-C never leaves a half-written file that the next step would read as
    complete.

    Parameters
    ----------
    path : Path
        Destination file.
    records : Iterable[dict]
        Records to write, one per line.

    Returns
    -------
    int
        Number of records written.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    n = 0
    with tmp.open("w", encoding="utf-8") as fh:
        for record in records:
            fh.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")))
            fh.write("\n")
            n += 1
    os.replace(tmp, path)
    return n


def write_json(path: Path, obj: object) -> None:
    """Write one compact JSON document, atomically (same rename trick as `write_jsonl`)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    os.replace(tmp, path)


def read_jsonl(path: Path) -> Iterator[dict]:
    """Yield the records of a JSON lines file, skipping blank lines."""
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                yield json.loads(line)


def load_dotenv(path: Path = ROOT / ".env") -> None:
    """Load `KEY=value` lines from the repo's root `.env` into `os.environ`.

    Only used for the WHO API credentials (ICD_CLIENT_ID, ICD_CLIENT_SECRET),
    which the author keeps in that gitignored file. A variable already set in
    the environment wins, so a one-off `ICD_CLIENT_ID=... uv run ...` still works.
    A missing file is not an error: the caller says which variable it lacks.
    """
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip("'\""))


def fetch_zip_members(*, url: str, zip_path: Path, members: dict[str, Path]) -> str:
    """Download a zip and extract chosen members to chosen paths.

    Used for the ATIH ClaML and the WHO mapping tables, both published as zips.

    Members are read by name and written by us, never with `extractall`, so a
    hostile path inside the archive ("../../.bashrc") cannot escape the
    destination.

    Parameters
    ----------
    url : str
        The zip to download.
    zip_path : Path
        Where to keep the zip (kept for the record, next to what it holds).
    members : dict[str, Path]
        Member name in the zip -> destination file. A name may also be a
        suffix, e.g. ".xml" picks the one member ending in ".xml", for archives
        whose member name changes with each edition.

    Returns
    -------
    str
        The sha256 of the zip, to log, so a silent republication under the same
        URL shows up in the build log.
    """
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    # A plain User-Agent: some servers (the ATIH's) reject Python's default one.
    req = urllib.request.Request(url, headers={"User-Agent": "justelaCIM-build"})
    with urllib.request.urlopen(req, timeout=300) as resp:
        zip_path.write_bytes(resp.read())
    with zipfile.ZipFile(zip_path) as zf:
        names = zf.namelist()
        for wanted, dest in members.items():
            found = [n for n in names if n == wanted] or [n for n in names if n.lower().endswith(wanted.lower())]
            if len(found) != 1:
                raise SystemExit(f"{zip_path.name}: expected one member matching {wanted!r}, found {found}")
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(zf.read(found[0]))
    return hashlib.sha256(zip_path.read_bytes()).hexdigest()

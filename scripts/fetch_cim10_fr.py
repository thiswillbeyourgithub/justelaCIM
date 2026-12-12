# /// script
# requires-python = ">=3.11"
# dependencies = ["click", "loguru"]
# ///
"""Download the ATIH CIM-10 FR (PMSI) classification in ClaML.

The ATIH publishes each yearly CIM-10 FR edition as a ClaML XML file (the ISO
format for classifications) zipped on atih.sante.fr. It carries everything
the French side of the site needs: chapters, blocks and the ~11 700 codes,
with inclusions, exclusions (and the codes they point to), definitions, notes,
the French-only extensions (e.g. F32.10, six characters) and the modifiers
(e.g. the 5th character "localisation" of the M chapter).

The zip and the extracted XML go to `data/raw/atih/`. The sha256 is logged so a
silent republication under the same URL shows up in the build log.

When the ATIH publishes a new edition, change `EDITION` and `URL` (the file
name holds the publication date, so it cannot be derived). The ClaML is found
on https://www.atih.sante.fr/ under "CIM-10 FR à usage PMSI".

Usage::

    uv run scripts/fetch_cim10_fr.py

Written by Claude Code (Opus 5.5).
"""

from __future__ import annotations

import hashlib
import sys
import urllib.request
import zipfile
from pathlib import Path

import click
from loguru import logger

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lib.common import RAW  # noqa: E402

EDITION = "2025"
URL = (
    "https://www.atih.sante.fr/sites/default/files/content/documents/"
    "cim10frfm2025syst_claml_20241216_0.zip"
)
OUT_DIR = RAW / "atih"
# The name build scripts open, independent of the edition's own file name.
XML_OUT = OUT_DIR / "cim10fr_claml.xml"


@click.command()
@click.option("--force", is_flag=True, help="Download again even if the XML is already there.")
def main(*, force: bool) -> None:
    """Fetch the ClaML zip and extract its single XML file."""
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    if XML_OUT.exists() and not force:
        logger.info(f"{XML_OUT.name} already there, use --force to fetch it again")
        return

    zip_path = OUT_DIR / URL.rsplit("/", 1)[1]
    logger.info(f"downloading CIM-10 FR {EDITION} from {URL}")
    # A plain User-Agent: the ATIH server rejects the default Python one at times.
    req = urllib.request.Request(URL, headers={"User-Agent": "justelaCIM-build"})
    with urllib.request.urlopen(req, timeout=120) as resp:
        zip_path.write_bytes(resp.read())
    logger.info(f"sha256 {hashlib.sha256(zip_path.read_bytes()).hexdigest()}  {zip_path.name}")

    with zipfile.ZipFile(zip_path) as zf:
        xmls = [n for n in zf.namelist() if n.lower().endswith(".xml")]
        if len(xmls) != 1:
            raise SystemExit(f"expected one XML in the zip, found {xmls}")
        # Read the member by name and write it ourselves rather than calling
        # extractall, so a hostile path inside the zip cannot escape OUT_DIR.
        XML_OUT.write_bytes(zf.read(xmls[0]))
    logger.info(f"extracted {xmls[0]} -> {XML_OUT.relative_to(RAW.parent.parent)}")


if __name__ == "__main__":
    main()

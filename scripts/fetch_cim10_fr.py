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

import sys
from pathlib import Path

import click
from loguru import logger

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lib.common import RAW, fetch_zip_members  # noqa: E402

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
    if XML_OUT.exists() and not force:
        logger.info(f"{XML_OUT.name} already there, use --force to fetch it again")
        return
    logger.info(f"downloading CIM-10 FR {EDITION} from {URL}")
    sha = fetch_zip_members(url=URL, zip_path=OUT_DIR / URL.rsplit("/", 1)[1], members={".xml": XML_OUT})
    logger.info(f"sha256 {sha}, extracted to {XML_OUT.relative_to(RAW.parent.parent)}")


if __name__ == "__main__":
    main()

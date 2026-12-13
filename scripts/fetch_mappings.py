# /// script
# requires-python = ">=3.11"
# dependencies = ["click", "loguru"]
# ///
"""Download the WHO ICD-10 <-> ICD-11 mapping tables.

The WHO publishes them with each ICD-11 release, as tab-separated text in
`mapping.zip`. Three of its files are kept, in `data/raw/who/mapping/`:

- `10To11MapToOneCategory.txt`: one ICD-11 target per ICD-10 entity, e.g.

      F32  Depressive episode  ->  6A70.Z  Single episode depressive disorder, unspecified

- `10To11MapToMultipleCategories.txt`: every ICD-11 target when an ICD-10
  concept was split (a block or a code whose content moved to several places);
- `11To10MapToOneCategory.txt`: one ICD-10 target per ICD-11 entity, keyed by
  the ICD-11 release URI (blocks have no code).

The `foundation_*` files (mapping to Foundation entities, not to codes) are not
used. The site shows these maps as "WHO correspondence", distinct from the
semantic neighbours, which are only suggestions.

Usage::

    uv run scripts/fetch_mappings.py

Written by Claude Code (Opus 5.5).
"""

from __future__ import annotations

import sys
from pathlib import Path

import click
from loguru import logger

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fetch_who import RELEASES  # noqa: E402
from lib.common import RAW, fetch_zip_members  # noqa: E402

OUT_DIR = RAW / "who" / "mapping"
FILES = ("10To11MapToOneCategory.txt", "10To11MapToMultipleCategories.txt", "11To10MapToOneCategory.txt")


@click.command()
@click.option("--release", default=RELEASES["icd11"], show_default=True, help="ICD-11 release whose tables to fetch.")
def main(*, release: str) -> None:
    """Fetch mapping.zip of the ICD-11 release and keep the three code-level tables."""
    url = f"https://icdcdn.who.int/static/releasefiles/{release}/mapping.zip"
    logger.info(f"downloading {url}")
    sha = fetch_zip_members(
        url=url, zip_path=OUT_DIR / f"mapping_{release}.zip", members={name: OUT_DIR / name for name in FILES}
    )
    logger.info(f"sha256 {sha}, extracted {len(FILES)} tables to {OUT_DIR.relative_to(RAW.parent.parent)}")


if __name__ == "__main__":
    main()

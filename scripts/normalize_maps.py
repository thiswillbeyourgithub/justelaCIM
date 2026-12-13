# /// script
# requires-python = ">=3.11"
# dependencies = ["click", "loguru"]
# ///
"""Turn the WHO ICD-10 <-> ICD-11 mapping tables into one lookup file.

Input: the three tables kept by `fetch_mappings.py` (tab separated, one header
line), plus `dist/work/cim10.jsonl` and `cim11.jsonl` to check that every
target exists. Output: `dist/work/maps.json`::

    {"cim10": {"F32":   [{"to": "578635574/unspecified", "primary": True}],
               "F32.1": [{"to": "399670840", "primary": True}],
               "A00-A09": [{"to": "1688127370", "primary": True},      # MapToOne
                           {"to": "257068234", "primary": False}, ...]}, # MapToMultiple
     "cim11": {"651947494": [{"to": "F32", "primary": True}]}}

ICD-10 keys are codes as in `cim10.jsonl` (chapters in Roman numerals, blocks
as ranges); ICD-11 keys and targets are linearization ids as in `cim11.jsonl`
("578635574/unspecified" is 6A70.Z). Read it as: F32.1 corresponds to the
ICD-11 entity 399670840 (6A70.1).

Why two ICD-10 -> ICD-11 tables: "MapToOne" gives the single best ICD-11
category, "MapToMultiple" every ICD-11 category an ICD-10 concept was split
into (a block, or a code whose content moved to several places). The site
shows the primary target first and the others as "also". ICD-11 -> ICD-10 has
only the one-target table.

The site labels these "WHO correspondence"; the semantic neighbours computed
later are shown apart, as suggestions.

Usage::

    uv run scripts/normalize_maps.py

Written by Claude Code (Opus 5.5).
"""

from __future__ import annotations

import csv
import sys
from pathlib import Path

import click
from loguru import logger

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fetch_mappings import OUT_DIR as MAP_DIR  # noqa: E402
from lib.common import WORK, read_jsonl, write_json  # noqa: E402
from normalize_cim11 import entity_id  # noqa: E402

OUT = WORK / "maps.json"
# How the 11To10 table spells "this ICD-11 entity has no ICD-10 counterpart"
# (36 rows in 2026-01) instead of leaving the cell empty.
NO_MAPPING = "No Mapping"


def read_table(path: Path) -> list[dict[str, str]]:
    """Read a WHO mapping table as dicts keyed by header name.

    The header names differ slightly between files ("ICD-11 FoundationURI" vs
    "ICD-11 Foundation URI"), so callers only use the stable ones: `icd10Code`,
    `icd11Code` and the column whose name starts with "Linearization".
    """
    with path.open(encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh, delimiter="\t", quoting=csv.QUOTE_NONE))


def linearization(row: dict[str, str]) -> str:
    """Return the linearization id of a row ("" when the row maps to nothing)."""
    uri = next(v for k, v in row.items() if k and k.startswith("Linearization"))
    return entity_id(uri.strip()) if uri else ""


def build_maps(*, one: list[dict], multiple: list[dict], back: list[dict]) -> dict[str, dict[str, list[dict]]]:
    """Combine the three tables into the `maps.json` structure.

    Parameters
    ----------
    one, multiple : list[dict]
        Rows of 10To11MapToOneCategory.txt and 10To11MapToMultipleCategories.txt.
    back : list[dict]
        Rows of 11To10MapToOneCategory.txt.

    Returns
    -------
    dict
        `{"cim10": {code: [...]}, "cim11": {id: [...]}}`, targets in table
        order, the primary one first, no duplicates.
    """
    cim10: dict[str, list[dict]] = {}

    def add(code: str, target: str, primary: bool) -> None:
        if not code or not target:  # 4 ICD-10 codes map to nothing
            return
        targets = cim10.setdefault(code, [])
        if all(t["to"] != target for t in targets):
            targets.append({"to": target, "primary": primary})

    for row in one:
        add(row["icd10Code"].strip(), linearization(row), True)
    for row in multiple:
        add(row["icd10Code"].strip(), linearization(row), False)

    cim11: dict[str, list[dict]] = {}
    for row in back:
        eid, code = linearization(row), row["icd10Code"].strip()
        if eid and code and code != NO_MAPPING:
            cim11[eid] = [{"to": code, "primary": True}]
    return {"cim10": cim10, "cim11": cim11}


def check(*, maps: dict, cim10_codes: set[str], cim11_ids: set[str]) -> dict[str, list[str]]:
    """Return, per side, the keys and targets that are not records (logged, not dropped)."""
    missing = {
        "cim10 keys": [c for c in maps["cim10"] if c not in cim10_codes],
        "cim10 targets": sorted({t["to"] for ts in maps["cim10"].values() for t in ts} - cim11_ids),
        "cim11 keys": [i for i in maps["cim11"] if i not in cim11_ids],
        "cim11 targets": sorted({t["to"] for ts in maps["cim11"].values() for t in ts} - cim10_codes),
    }
    return {k: v for k, v in missing.items() if v}


@click.command()
@click.option("--out", type=click.Path(path_type=Path), default=OUT, show_default=True)
def main(*, out: Path) -> None:
    """Build dist/work/maps.json from the WHO tables."""
    maps = build_maps(
        one=read_table(MAP_DIR / "10To11MapToOneCategory.txt"),
        multiple=read_table(MAP_DIR / "10To11MapToMultipleCategories.txt"),
        back=read_table(MAP_DIR / "11To10MapToOneCategory.txt"),
    )
    n_multi = sum(len(t) > 1 for t in maps["cim10"].values())
    logger.info(f"{len(maps['cim10'])} ICD-10 codes mapped ({n_multi} to several ICD-11 entities), "
                f"{len(maps['cim11'])} ICD-11 entities mapped back")
    missing = check(
        maps=maps,
        cim10_codes={r["code"] for r in read_jsonl(WORK / "cim10.jsonl")},
        cim11_ids={r["id"] for r in read_jsonl(WORK / "cim11.jsonl")},
    )
    for what, items in missing.items():
        logger.warning(f"{len(items)} {what} not in the records, e.g. {items[:8]}")
    write_json(out, maps)
    logger.info(f"wrote {out}")


if __name__ == "__main__":
    main()

"""Tests for scripts/normalize_maps.py on rows shaped like the WHO tables.

Written by Claude Code (Opus 5.5).
"""

from __future__ import annotations

from pathlib import Path

from normalize_maps import build_maps, check, read_table

MMS = "http://id.who.int/icd/release/11/2026-01/mms"
HEAD10 = ("10ClassKind\t10DepthInKind\ticd10Code\ticd10Chapter\ticd10Title\t11ClassKind\t11DepthInKind\t"
          "ICD-11 FoundationURI\tLinearization (releaseURI)\ticd11Code\ticd11Chapter\ticd11Title\t2026-Jan-17")


def row10(code: str, uri: str) -> dict[str, str]:
    """One 10To11 row, with only the columns the builder reads filled."""
    return {"icd10Code": code, "Linearization (releaseURI)": uri, "icd11Code": "x"}


def test_primary_first_then_multiple_without_duplicates():
    maps = build_maps(
        one=[row10("F32", f"{MMS}/578635574/unspecified"), row10("A00-A09", f"{MMS}/1688127370")],
        multiple=[row10("F32", f"{MMS}/578635574/unspecified"), row10("A00-A09", f"{MMS}/257068234"),
                  row10("A00-A09", f"{MMS}/1688127370")],
        back=[],
    )
    assert maps["cim10"]["F32"] == [{"to": "578635574/unspecified", "primary": True}]
    assert maps["cim10"]["A00-A09"] == [
        {"to": "1688127370", "primary": True},
        {"to": "257068234", "primary": False},
    ]


def test_unmapped_rows_are_skipped():
    maps = build_maps(one=[row10("U99", "")], multiple=[], back=[
        {"Linearization (release) URI": f"{MMS}/42", "icd10Code": ""},
        # The 11To10 table spells "maps to nothing" as a literal (36 rows in 2026-01).
        {"Linearization (release) URI": f"{MMS}/2144774073", "icd10Code": "No Mapping"},
    ])
    assert maps == {"cim10": {}, "cim11": {}}


def test_back_map_keyed_by_linearization_id():
    maps = build_maps(one=[], multiple=[], back=[
        {"Linearization (release) URI": f"{MMS}/651947494", "icd11Code": "6A70.2", "icd10Code": "F32"},
    ])
    assert maps["cim11"] == {"651947494": [{"to": "F32", "primary": True}]}


def test_check_reports_targets_outside_records():
    maps = {"cim10": {"F32": [{"to": "1"}], "Z99.9": [{"to": "2"}]}, "cim11": {"1": [{"to": "F32"}]}}
    assert check(maps=maps, cim10_codes={"F32"}, cim11_ids={"1"}) == {
        "cim10 keys": ["Z99.9"],
        "cim10 targets": ["2"],
    }


def test_read_table_uses_header_names(tmp_path: Path):
    path = tmp_path / "t.txt"
    line = "\t".join(["category", "2", "F32.1", "V", "Moderate \"depressive\" episode", "category", "2",
                      "http://id.who.int/icd/entity/399670840", f"{MMS}/399670840", "6A70.1", "06", "t"])
    path.write_text(HEAD10 + "\n" + line + "\n", encoding="utf-8")
    rows = read_table(path)
    # QUOTE_NONE: a stray quote in a title must not swallow the next columns.
    assert rows[0]["icd10Title"] == 'Moderate "depressive" episode'
    assert build_maps(one=rows, multiple=[], back=[])["cim10"] == {"F32.1": [{"to": "399670840", "primary": True}]}

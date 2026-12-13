"""Tests for scripts/lib/changelog.py (the "What's new" JSON).

Written by Claude Code (Opus 5.5).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from lib.changelog import compile_changelog, parse_release

ROOT = Path(__file__).resolve().parents[1]

GOOD = """# 0.2.0 (2027-01-15)

## New

- A thing
  that wraps.
  - Une chose
    sur deux lignes.
- Another.
  - Une autre.

## Fixed

- A bug.
  - Un bogue.
"""


def test_parse_release() -> None:
    rel = parse_release(GOOD)
    assert rel["version"] == "0.2.0" and rel["date"] == "2027-01-15"
    assert [s["key"] for s in rel["sections"]] == ["new", "fixed"]
    assert rel["sections"][0]["items"][0] == {"en": "A thing that wraps.", "fr": "Une chose sur deux lignes."}
    assert len(rel["sections"][0]["items"]) == 2


@pytest.mark.parametrize("bad", [
    "# 0.2.0\n",                                        # no date
    "# 0.2.0 (2027-01-15)\n\n## Misc\n",                 # unknown section
    "# 0.2.0 (2027-01-15)\n\n- orphan\n  - orphelin\n",  # bullet before a section
    "# 0.2.0 (2027-01-15)\n\n## New\n\n- English only\n",  # no French twin
    "# 0.2.0 (2027-01-15)\n\n## New\n\n- a\n  - b\n  - c\n",  # two twins
])
def test_parse_release_refuses(bad: str) -> None:
    with pytest.raises(ValueError):
        parse_release(bad)


def test_compile_sorts_newest_first_and_checks_folder(tmp_path: Path) -> None:
    for version in ("0.9.0", "0.10.0"):
        (tmp_path / version).mkdir()
        (tmp_path / version / "changelog.md").write_text(GOOD.replace("0.2.0", version))
    assert [r["version"] for r in compile_changelog(tmp_path)["releases"]] == ["0.10.0", "0.9.0"]
    (tmp_path / "1.0.0").mkdir()
    (tmp_path / "1.0.0" / "changelog.md").write_text(GOOD)
    with pytest.raises(ValueError):
        compile_changelog(tmp_path)


def test_the_real_changelogs_compile() -> None:
    assert compile_changelog(ROOT / "docs" / "changelog")["releases"]

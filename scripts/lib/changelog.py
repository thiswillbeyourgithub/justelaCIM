"""Compile `docs/changelog/<version>/changelog.md` into the JSON the "What's new" popup reads.

One file per release, written by hand in this exact shape::

    # 0.2.0 (2027-01-15)

    ## New

    - English bullet.
      - Le même point en français.

    ## Fixed

    - ...
      - ...

The `##` headings are one of SECTIONS (their labels come from web/strings.json,
`cl_<key>`, so the JSON carries keys, not words). Every English bullet must carry
its French twin as a single nested bullet: a release note that only one language
can read is a bug, so this raises instead of shipping it. Plain text only (the
popup sets textContent), so Markdown markup inside a bullet would show as is.

Output (newest release first)::

    {"releases": [{"version": "0.2.0", "date": "2027-01-15",
                   "sections": [{"key": "new", "items": [{"en": "...", "fr": "..."}]}]}]}

Written by Claude Code (Opus 5.5).
"""

from __future__ import annotations

import re
from pathlib import Path

SECTIONS = ("new", "changed", "fixed", "removed")

_TITLE = re.compile(r"# (\d+\.\d+\.\d+) \((\d{4}-\d{2}-\d{2})\)")


def parse_release(text: str, *, where: str = "changelog") -> dict:
    """Parse one changelog.md.

    Parameters
    ----------
    text : str
        The file content.
    where : str
        Name used in error messages (the file path).

    Returns
    -------
    dict
        ``{"version", "date", "sections": [{"key", "items": [{"en", "fr"}]}]}``.

    Raises
    ------
    ValueError
        On a bad title, an unknown section, a bullet outside a section, or a
        bullet without its French twin.
    """
    lines = text.splitlines()
    m = _TITLE.fullmatch(lines[0].strip()) if lines else None
    if not m:
        raise ValueError(f"{where}: first line must be '# X.Y.Z (YYYY-MM-DD)'")
    release = {"version": m.group(1), "date": m.group(2), "sections": []}
    section = item = None
    field = None  # "en" or "fr": where an indented continuation line goes
    for n, raw in enumerate(lines[1:], start=2):
        line = raw.rstrip()
        if not line.strip():
            continue
        if line.startswith("## "):
            key = line[3:].strip().lower()
            if key not in SECTIONS:
                raise ValueError(f"{where}:{n}: unknown section {line[3:]!r}, expected one of {SECTIONS}")
            section = {"key": key, "items": []}
            release["sections"].append(section)
            item = None
        elif line.startswith("- "):
            if section is None:
                raise ValueError(f"{where}:{n}: bullet before any '## ' section")
            item = {"en": line[2:].strip(), "fr": ""}
            section["items"].append(item)
            field = "en"
        elif re.match(r"\s+- ", line):
            if item is None or item["fr"]:
                raise ValueError(f"{where}:{n}: a nested bullet must be the single French twin of an English one")
            item["fr"] = line.strip()[2:].strip()
            field = "fr"
        elif line.startswith(" ") and item is not None:
            item[field] += " " + line.strip()
        else:
            raise ValueError(f"{where}:{n}: unexpected line {line!r}")
    for sec in release["sections"]:
        for it in sec["items"]:
            if not it["fr"]:
                raise ValueError(f"{where}: {it['en'][:60]!r} has no French twin")
    return release


def _semver(version: str) -> tuple[int, ...]:
    return tuple(int(x) for x in version.split("."))


def compile_changelog(root: Path) -> dict:
    """Every release under `root` (docs/changelog), newest first.

    Raises
    ------
    ValueError
        When a folder name and the version in its title disagree, or a file is malformed.
    """
    releases = []
    for path in root.glob("*/changelog.md"):
        rel = parse_release(path.read_text(encoding="utf-8"), where=str(path))
        if rel["version"] != path.parent.name:
            raise ValueError(f"{path}: title says {rel['version']}, folder says {path.parent.name}")
        releases.append(rel)
    releases.sort(key=lambda r: _semver(r["version"]), reverse=True)
    return {"releases": releases}

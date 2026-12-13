"""The site version and its changelog stay together.

Every shipped change bumps `web/version.js` and adds
`docs/changelog/<version>/changelog.md` (see CLAUDE.md, "Versioning"). This
refuses a version whose changelog is missing or misnamed, so the "What's new"
popup never opens on nothing.

Written by Claude Code (Opus 5.5).
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def current_version() -> str:
    """The version string written in web/version.js."""
    m = re.search(r'__APP_VERSION__\s*=\s*"(\d+\.\d+\.\d+)"', (ROOT / "web" / "version.js").read_text())
    assert m, "web/version.js must set window.__APP_VERSION__ to a semver string"
    return m.group(1)


def test_current_version_has_a_changelog() -> None:
    version = current_version()
    path = ROOT / "docs" / "changelog" / version / "changelog.md"
    assert path.exists(), f"missing {path.relative_to(ROOT)}"
    first = path.read_text().splitlines()[0]
    assert re.fullmatch(rf"# {re.escape(version)} \(\d{{4}}-\d{{2}}-\d{{2}}\)", first), first


def test_every_changelog_is_named_by_semver() -> None:
    for d in (ROOT / "docs" / "changelog").iterdir():
        assert re.fullmatch(r"\d+\.\d+\.\d+", d.name), d.name
        assert (d / "changelog.md").exists(), d

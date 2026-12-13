"""Text folding shared by the search service and the build scripts.

Kept apart from `ranking.py` and free of third-party imports, so the build
scripts that only need `fold` (and do not depend on numpy) can import it.

Written by Claude Code (Opus 5.5).
"""

import unicodedata


def fold(text: str) -> str:
    """Fold case and accents so that "sequelle" matches "Séquelle".

    The single Python definition: the ranking module and, through
    `scripts/lib/common.py`, the build scripts import it, and the browser mirrors it in JS
    (`s.normalize("NFD").replace(/\\p{Diacritic}/gu, "").toLowerCase()`), so a
    query and the indexed text are always compared in one form.

    Parameters
    ----------
    text : str
        Any text.

    Returns
    -------
    str
        Lowercase text without diacritics.
    """
    decomposed = unicodedata.normalize("NFD", text)
    return "".join(c for c in decomposed if not unicodedata.combining(c)).lower()

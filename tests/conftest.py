"""Make `scripts/` importable from the tests, the way the scripts import `lib`.

Written by Claude Code (Opus 5.5).
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

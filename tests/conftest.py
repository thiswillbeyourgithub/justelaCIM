"""Make `scripts/` and `server/` importable from the tests, the way the scripts import them.

Written by Claude Code (Opus 5.5).
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "server"))

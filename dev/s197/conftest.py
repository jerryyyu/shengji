from pathlib import Path
import sys


# The research tests import from dev and reuse the server's policy fixtures.
root = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(root), str(root / "server" / "tests")]

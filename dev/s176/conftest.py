from pathlib import Path
import sys


# The research tests reuse the server's engine and policy fixtures.
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "server" / "tests"))

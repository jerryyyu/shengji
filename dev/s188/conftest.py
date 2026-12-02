from pathlib import Path
import sys


root = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(root), str(root / "dev" / "s170")]

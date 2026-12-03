from pathlib import Path
import sys


# The checkout runner starts in server, while these tests import the repository’s dev package.
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

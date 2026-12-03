from pathlib import Path
import sys


# The checkout runner starts in server, while these tests import dev.alphamu_endgame.
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

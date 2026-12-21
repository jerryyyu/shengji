"""Offline bytecode must retain the sources used to identify MC candidates."""

import runpy
import sys
from pathlib import Path
from unittest.mock import patch

from shengji.ai.mcbot import MCBot
from shengji.engine import ballot


def test_boot_bytecode_keeps_mc_ballot_sources():
    root = Path(__file__).resolve().parents[2]
    compiler = root / "web" / "ios" / "pybot" / "compile_payload.py"
    compiled = set(runpy.run_path(str(compiler))["BOOT_MODULES"])

    # Observe the real digest walk so changes to its depth or dispatch also
    # change the protected set. Native extensions already use binary identity.
    with patch.object(ballot, "_fingerprint", wraps=ballot._fingerprint) as fingerprint:
        ballot.mc_ballot(MCBot)
    sources = set()
    for call in fingerprint.call_args_list:
        module = sys.modules[ballot._module_name_of(call.args[0])]
        if module.__file__ and module.__file__.endswith(".py"):
            sources.add(Path(module.__file__).resolve().relative_to(root / "server").as_posix())
    assert "shengji/ai/mcbot.py" in sources
    assert not compiled & sources, sorted(compiled & sources)

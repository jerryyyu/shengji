"""check_mps_unsafe.py: .norm(dtype=) calls are refused under the scanned roots; vector_norm passes."""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
spec = importlib.util.spec_from_file_location("check_mps_unsafe", SCRIPTS / "check_mps_unsafe.py")
cmu = importlib.util.module_from_spec(spec)
sys.modules["check_mps_unsafe"] = cmu
spec.loader.exec_module(cmu)


@pytest.mark.parametrize("src", [
    "n = p.grad.detach().norm(dtype=torch.float32)\n",
    "n = torch.norm(x, dtype=torch.float32)\n",
    "n = x.norm(\n    2,\n    dtype=torch.float32,\n)\n",
])
def test_norm_with_dtype_is_refused(src):
    assert cmu.norm_dtype_lines(src, "x.py") == [1]


@pytest.mark.parametrize("src", [
    "n = torch.linalg.vector_norm(x, dtype=torch.float32)\n",
    "n = torch.stack(play).norm()\n",
    "n = x.norm(p=2, dim=-1)\n",
    "n = x.to(dtype=torch.float32).norm()\n",
    "# x.norm(dtype=torch.float32)\n",
])
def test_safe_forms_pass(src):
    assert cmu.norm_dtype_lines(src, "x.py") == []


def _tree(tmp_path, rel, text):
    p = tmp_path / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)


def test_main_scans_the_roots_only(tmp_path, capsys):
    bad = "def f(g):\n    return g.norm(dtype=None)\n"
    _tree(tmp_path, "server/shengji/train/a.py", bad)
    _tree(tmp_path, "dev/s1/b.py", bad)
    _tree(tmp_path, "server/shengji/engine/c.py", bad)  # outside the roots
    _tree(tmp_path, "server/shengji/ai/ok.py", "import torch\nn = torch.linalg.vector_norm(torch.ones(2))\n")
    assert cmu.main(["--repo", str(tmp_path)]) == 1
    out = capsys.readouterr().out.splitlines()
    assert out == [
        f"server/shengji/train/a.py:2: mps-unsafe-norm: {cmu.FIX}",
        f"dev/s1/b.py:2: mps-unsafe-norm: {cmu.FIX}",
    ]
    assert "vector_norm" in cmu.FIX


def test_main_clean_tree_and_parse_error(tmp_path):
    _tree(tmp_path, "dev/ok.py", "x = 1\n")
    assert cmu.main(["--repo", str(tmp_path)]) == 0
    _tree(tmp_path, "dev/broken.py", "def (:\n")
    assert cmu.main(["--repo", str(tmp_path)]) == 2


def test_repository_is_clean():
    assert cmu.main([]) == 0

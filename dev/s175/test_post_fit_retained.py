"""Preserve the unweighted retained-outcome contract from fit through selection."""
import json
from pathlib import Path
import shutil

import pytest

from test_post_fit import _readout_ckpt, post_fit, ur, us
from test_post_fit import inputs as inputs


def test_post_fit_polishes_an_unweighted_retained_outcome_cache(inputs, tmp_path):
    _, (train, _, _) = inputs
    source, = map(Path, json.loads((Path(train) / "manifest.json").read_bytes())["stores"])
    retained = tmp_path / "outcomes"
    (retained / "shards").mkdir(parents=True)
    manifest = retained / "manifest.json"
    shutil.copyfile(source / "manifest.json", manifest)
    for sidecar in (source / "shards").glob("*.json"):
        shutil.copyfile(sidecar, retained / "shards" / sidecar.name)
    outcome_pin = f"{retained}={us.sha256_file(manifest)}"
    fit, init = tmp_path / "A", _readout_ckpt(tmp_path)
    assert ur.main(["train", "--out", str(fit), "--data", train, "--calib-data", train,
                    "--init-readout-ckpt", str(init), "--threads", "1", "--loader-threads", "1",
                    "--rounds-per-batch", "2", "--calib-rows", "32", "--store-map", f"{source}={retained}",
                    "--outcome-manifest-pin", outcome_pin]) == 0
    recipe = json.loads((fit / "run.json").read_text())
    argv = ["--fit", str(fit), "--fit-settings-sha256", post_fit.settings_digest(recipe),
            "--init-sha256", us.sha256_file(init), "--cache-sample-rows", "2000", "--arm", "A", "--device", "cpu"]
    for worker in range(post_fit.WORKERS):
        assert post_fit.main([*argv, "--cache-worker", str(worker)]) == 0
    cache = fit / "cache"
    marker = cache / ur.CACHE_ENCODE
    encoded = json.loads(marker.read_text())
    assert encoded["outcome_manifest_pins"] == {str(retained): us.sha256_file(manifest)}
    assert "corpus_weight" not in json.loads((cache / "DONE.0").read_text())
    marker.write_text(json.dumps({**encoded, "outcome_manifest_pins": {str(retained): "0" * 64}}))
    with pytest.raises(ValueError, match="cache does not match"):
        post_fit.main([*argv, "--polish"])
    marker.write_text(json.dumps(encoded))
    assert post_fit.main([*argv, "--polish"]) == 0
    assert (fit / "polish/selected.pt").is_file()

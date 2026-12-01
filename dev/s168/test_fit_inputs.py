import hashlib
import json
import shutil

import pytest

from shengji import releases
from shengji.train.belief_history import SCHEMA as HISTORY_SCHEMA
from shengji.train.belief_labels import SCHEMA as LABEL_SCHEMA

import fit_inputs as fit


def _write(path, obj):
    raw = json.dumps(obj).encode()
    path.write_bytes(raw)
    return hashlib.sha256(raw).hexdigest()


def test_fit_plan_binds_source_transfer_and_checkpoint(tmp_path):
    fleet = tmp_path / "fleet"
    bindings = {}
    for i in fit.LEGS:
        leg = fleet / fit._leg(i)
        extract = leg / "rt4-extract"
        (extract / "hist").mkdir(parents=True)
        store = leg / "store"
        store.mkdir()
        source_manifest = _write(store / "manifest.json", {"run_id": str(i)})
        terminal = leg / "store.terminal.0.json"
        terminal_sha = _write(terminal, dict(status="completed", returncode=0,
                                             leg_seal=dict(manifest_sha256=source_manifest)))
        bindings[str(i)] = dict(manifest=str(store / "manifest.json"), manifest_sha256=source_manifest,
                                terminal=str(terminal), terminal_sha256=terminal_sha)
        rows = {"train": 10, "calib": 5, "test": 5}
        lsha = _write(extract / "manifest.json", dict(schema=LABEL_SCHEMA, status="complete", failed_clusters=[],
                      stores=[str(store)], chunks=[{"files": {s: {"file": f"{s}.npz", "rows": n}
                                                              for s, n in rows.items()}}]))
        _write(extract / "hist/manifest.json", dict(schema=HISTORY_SCHEMA, source_extract_manifest_sha256=lsha,
                                                   files={f"{s}.npz": "digest" for s in rows}))
        for split in fit.SPLITS:
            for sub in (extract, extract / "hist"):
                (sub / f"{split}.npz").write_bytes(split.encode())
        _write(leg / "extract.out", dict(status="PASS", terminal_sha256=terminal_sha,
                                         store=str(store), out=str(extract),
                                         split_rows={s: {"rows": n} for s, n in rows.items()}))
    cohort = json.dumps(dict(schema=fit.COHORT_SCHEMA, source_legs=bindings,
                             fit_disjointness=dict(fit_legs=list(fit.LEGS), overlap=0))).encode()
    plan, transfer = fit.project_inputs(fleet, cohort)
    files = transfer.decode().splitlines()
    assert len(files) == 8 * 6 and not any("test.npz" in f for f in files)
    assert plan["payload_bytes"] == sum((fleet / f).stat().st_size for f in files)
    data = tmp_path / "data"
    for f in files:
        path = data / f
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(fleet / f, path)
    pins = fit.check_local(plan, data)
    assert len(pins) == 16

    torch = pytest.importorskip("torch")
    init_sha = releases.load(55)["env"]["SHENGJI_PV_BELIEF_SHA256"]
    checkpoint = tmp_path / "best.pt"
    saved = dict(args=dict(row_frac=1.0, exclude_seed_window=[], belief_head_only=True, eval_rows="all", init_sha256=init_sha,
                           data=[str(data / fit._leg(i) / "rt4-extract") for i in fit.LEGS]),
                 init=dict(sha256=init_sha), refresh_inputs=pins)
    torch.save(saved, checkpoint)
    assert fit.check_checkpoint(plan, data, checkpoint) == pins
    saved["args"]["max_train_rows"] = 32000
    torch.save(saved, checkpoint)
    with pytest.raises(ValueError, match="row-capped checkpoint"):
        fit.check_checkpoint(plan, data, checkpoint)
    saved["args"]["max_train_rows"] = None
    torch.save(saved, checkpoint)
    assert fit.check_checkpoint(plan, data, checkpoint) == pins
    saved["args"]["data"] = saved["args"]["data"][:-1]
    torch.save(saved, checkpoint)
    with pytest.raises(ValueError, match="planned fit inputs"):
        fit.check_checkpoint(plan, data, checkpoint)
    (data / files[-1]).write_bytes(b"truncated")
    with pytest.raises(ValueError, match="local fit input differs"):
        fit.check_local(plan, data)

"""The served CWV loader binds a checkpoint's declared encoder version to its model.

The identity gate validates the version the METADATA declares while
inference encodes at the version the MODEL CONFIG carries; the loader
refuses a checkpoint where the two disagree.
"""

from __future__ import annotations

import os

import pytest

from shengji.ai import cwv_policy
from shengji.ai.cwv_policy import CWVCheckpointMismatch
from shengji.rl.value_checkpoint import save_checkpoint
from shengji.rl.value_model import ValueModelConfig, ValueNetwork
from tests.test_cwv_encoder_v2 import REAL_CHECKPOINT


def _net(version: int) -> ValueNetwork:
    return ValueNetwork(ValueModelConfig(
        architecture="mlp", width=8, history_layers=1, attention_heads=1, feedforward_width=16,
        public_dim=532 if version == 1 else 561, enc_version=version))


def _save(path, model_version, metadata_version=None, *, extra=None):
    meta = {"encoder": cwv_policy.local_encoder_identity(metadata_version or model_version)}
    if metadata_version is None:                      # archived shape: no declaration
        meta["encoder"] = {k: v for k, v in meta["encoder"].items() if k != "enc_version"}
    meta.update(extra or {})
    save_checkpoint(path, _net(model_version), metadata=meta)
    return path


@pytest.fixture(autouse=True)
def _fresh_policy_cache():
    cwv_policy._cached_checkpoint.cache_clear()
    yield
    cwv_policy._cached_checkpoint.cache_clear()


LOADERS = [("policy", cwv_policy.load_cwv_checkpoint, CWVCheckpointMismatch)]


@pytest.mark.parametrize("label,loader,error", LOADERS, ids=["policy"])
@pytest.mark.parametrize("model_version,metadata_version", [(2, 1), (1, 2)])
def test_a_declared_version_that_is_not_the_models_is_refused(
        tmp_path, label, loader, error, model_version, metadata_version):
    path = _save(tmp_path / f"m{model_version}-i{metadata_version}.pt",
                 model_version, metadata_version)
    with pytest.raises(error, match=f"declares encoder v{metadata_version} but the model "
                                    f"config is encoder v{model_version}"):
        loader(path)


@pytest.mark.parametrize("label,loader,error", LOADERS, ids=["policy"])
def test_a_v2_model_with_no_declared_version_is_refused_not_defaulted(
        tmp_path, label, loader, error):
    path = _save(tmp_path / "m2-undeclared.pt", 2, metadata_version=None)
    with pytest.raises(error, match="declares no encoder version but the model config is "
                                    "encoder v2"):
        loader(path)


@pytest.mark.parametrize("label,loader,error", LOADERS, ids=["policy"])
@pytest.mark.parametrize("version", [1, 2])
def test_a_consistent_checkpoint_loads_at_its_version(tmp_path, label, loader, error, version):
    path = _save(tmp_path / f"m{version}-i{version}.pt", version, version)
    model = loader(path)[0]
    assert model.config.enc_version == version
    assert model.config.public_dim == (532 if version == 1 else 561)


@pytest.mark.parametrize("label,loader,error", LOADERS, ids=["policy"])
def test_a_v1_model_with_no_declared_version_is_v1(tmp_path, label, loader, error):
    path = _save(tmp_path / "m1-undeclared.pt", 1, metadata_version=None)
    assert loader(path)[0].config.enc_version == 1


@pytest.mark.skipif(not os.path.exists(REAL_CHECKPOINT), reason="needs the archived CWV checkpoint")
@pytest.mark.parametrize("label,loader,error", LOADERS, ids=["policy"])
def test_the_archived_checkpoint_still_loads_through_the_served_loader(label, loader, error):
    model = loader(REAL_CHECKPOINT)[0]
    assert model.config.enc_version == 1 and model.config.public_dim == 532


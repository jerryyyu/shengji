import numpy as np
import torch

from dev.s201.replayed_policy_loss import frozen_card_states, replay_policy_batch, replayed_policy_loss
from tests.test_unified_readout import _model
from test_policy_recall import capture  # noqa: F401


def test_harvest_to_frozen_trunk_to_served_policy_scores(capture, tmp_path):
    cluster, ref = capture
    model, served = _model(tmp_path)
    model.eval()
    pairs = replay_policy_batch(cluster, [ref])
    actor = pairs[0][1]
    states = frozen_card_states(model, [actor])
    with torch.no_grad():
        logits = model.p_head(states)[0, :, 0].numpy()
    np.testing.assert_allclose(logits, served.policy_logits(actor), atol=1e-5, rtol=1e-5)
    loss = replayed_policy_loss(model, cluster, [ref], temperature=0.5)
    opt = torch.optim.SGD(model.p_head.parameters(), lr=0.01)
    loss.backward()
    assert all((p.grad is not None) == name.startswith("p_head.") for name, p in model.named_parameters())
    opt.step()
    assert replayed_policy_loss(model, cluster, [ref], temperature=0.5).item() < loss.item()

    from dev.s201.policy_recall import score
    from shengji.ai import unified_readout_numpy as runtime

    path = tmp_path / "updated.npz"
    heads = {key: value.detach().numpy() for key, value in model.state_dict().items()
             if key.startswith(("p_head.", "q_head."))}
    digest = runtime.save_package(path, model.config, served.trunk.w, heads, served.r,
                                  {"temperature": served.metadata["temperature"]})
    updated = runtime.load_unified_readout_numpy(path, digest)
    report = score(cluster, [ref], served, updated)
    assert report["decisions"][0]["source_ref"] == ref
    assert report["all"]["decisions"] == report["single_card_pick"]["decisions"] == 1
    assert np.max(np.abs(updated.policy_logits(actor) - logits)) > 1e-6

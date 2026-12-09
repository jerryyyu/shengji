"""Match the polish weighting mode to the pinned fit recipe before held-out evaluation."""
import pytest

import heldout_loss
import post_fit


@pytest.mark.parametrize("weighted", [False, True])
def test_polish_selection_requires_the_fits_weighting_mode(tmp_path, weighted):
    fit_pin, selected_pin = "a" * 64, "b" * 64
    timestamp = "2026-01-01T00:00:00Z"
    status = tmp_path / "status.log"
    status.write_text(
        f"{timestamp} POLISH START shards=1 epochs={post_fit.POLISH_EPOCHS} body_params=16 ckpt={fit_pin} "
        f"corpus_weighted={weighted} init calib {{}}\n"
        f"{timestamp} POLISH DONE best_epoch=1 calib {{}} sha256={selected_pin}\n",
    )
    selected = tmp_path / "selected.pt"
    assert heldout_loss._polish_selection(selected, fit_pin, corpus_weighted=weighted) == (1, selected_pin)
    with pytest.raises(ValueError, match="expected one completed polish"):
        heldout_loss._polish_selection(selected, fit_pin, corpus_weighted=not weighted)

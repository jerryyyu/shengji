"""The deal key and the prior's root rows are leaf modules: one definition each, shared by serving
and training, and loading them pulls in no training pipeline."""
import random
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from shengji.engine.cards import make_deck
from shengji.rl import value_afterstate
from shengji.train import data, deal_identity, policy_prior, prior_rows


def test_one_deal_key_function_and_error_class():
    assert data.deal_key is deal_identity.deal_key
    assert data.TrainDataError is deal_identity.TrainDataError
    assert data.DEAL_KEY_SCHEMA == deal_identity.DEAL_KEY_SCHEMA == value_afterstate.DEAL_KEY_SCHEMA


@pytest.mark.parametrize("seed", range(8))
def test_the_deal_key_matches_the_afterstate_recipe(seed):
    deck = make_deck()
    random.Random(seed).shuffle(deck)
    key = deal_identity.deal_key(deck)
    assert key == value_afterstate._deal_key(SimpleNamespace(deck=deck))
    assert key.startswith("deck:") and len(key) == len("deck:") + 64


def test_the_deal_key_refuses_a_deck_that_was_not_dealt():
    with pytest.raises(deal_identity.TrainDataError):
        deal_identity.deal_key(make_deck()[:-1])
    with pytest.raises(deal_identity.TrainDataError):
        deal_identity.deal_key(tuple(make_deck()))


def test_the_trainer_reexports_the_root_rows():
    for name in prior_rows.__all__:
        assert getattr(policy_prior, name) is getattr(prior_rows, name)


def test_the_leaf_modules_load_no_training_pipeline():
    code = ("import sys\n"
            "from shengji.train import deal_identity, prior_rows\n"
            "heavy = ('shengji.train.data', 'shengji.harvest.trajectory', 'shengji.harvest.ballot_capture',\n"
            "         'shengji.train.policy_prior', 'shengji.train.cwv_data')\n"
            "print(sorted(name for name in heavy if name in sys.modules))\n")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True,
                         cwd=Path(__file__).resolve().parents[1])
    assert out.stdout.strip() == "[]"

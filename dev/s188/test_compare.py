from copy import deepcopy

import pytest

from dev.s188.compare import compare


BASE, HEAD = "a" * 40, "b" * 40


def captured(head):
    cards = ["H4"] * 8
    outcome = dict(banker=0, trump_suit="D", trump_rank="2", kitty=cards)
    decisions = [
        dict(site="declare", seat=i % 4, final=i >= 100, admitted=i == 100,
             values=[0.5] if i == 100 else [], leaf_sha256="e" * 64, choice=[])
        for i in range(104)
    ]
    decisions.append(dict(site="bury", seat=0, final=False, admitted=True, values=[0.25],
                          leaf_sha256="f" * 64, choice=cards))
    return dict(schema="s188-site-deal-v1", source_head=head, index=0, seed=5, decisions=decisions, outcome=outcome)


def run(a, b, count=1):
    return compare(a, b, base_head=BASE, candidate_head=HEAD, seed0=5, count=count)


def test_fixture_and_missing_cohort():
    a, b = captured(BASE), captured(HEAD)
    b["decisions"][100]["values"] = [0.500009]
    assert run([a], [b])["identity"] == "FIXTURE"
    with pytest.raises(ValueError, match="incomplete cohort"):
        run([a], [b], 160)


@pytest.mark.parametrize("changes", [
    {"leaf_sha256": "0" * 64}, {"values": [0.500011]}, {"values": [float("nan")]},
    {"values": []}, {"values": [0.5, 0.5]}, {"choice": ["D2"]}, {"seat": 3}, {"admitted": False},
])
def test_decision_mutants(changes):
    a, b = captured(BASE), captured(HEAD)
    b["decisions"][100].update(changes)
    with pytest.raises(ValueError):
        run([a], [b])


def test_wrong_sources_and_symmetric_missing_decision():
    a = captured(BASE)
    with pytest.raises(ValueError):
        run([a], [deepcopy(a)])
    b = captured(HEAD)
    for row in (a, b):
        row["decisions"].pop(4)
    with pytest.raises(ValueError):
        run([a], [b])

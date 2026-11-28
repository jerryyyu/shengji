"""The guard behind PUBLISHED_SOURCE_SHA256 (cwv_data / cwv_policy).

memory.py, encode.py and encode_versions.py are hashed into every identity at their PRE-CHANGE
digests, because a 2026-09-19 speed change (one Memory per encode instead of two or three) was
proven byte-identical and re-hashing would have refused every archived checkpoint.  Pinning the
digest removes "any edit is caught"; THIS test replaces it with "any byte change ON THESE
SAMPLED STATES is caught": it rebuilds the encoder output and Memory's public surface over
120 deterministic SmartBot states x 4 seats and compares digests to a golden written by the
pre-change tree.  That is a weaker guarantee than a source digest, not a stronger one: a
behavioural change confined to states this sample never visits would pass.  The pin is
therefore for changes ARGUED to be semantics-preserving (a refactor) and checked here; it is
NOT a licence to extend PUBLISHED_SOURCE_SHA256 over a semantic change.  If you change those
files and this fails, you changed the bytes -- then the identity MUST move and this golden
MUST NOT simply be regenerated.

The original sample is first-round rank-2 states only, so a byte change confined to other trump
ranks, fixed bankers or no-trump would pass it.  tests/data/encoder_bytes_golden_sampled.json
adds states dealt by ``harvest.trajectory.start_round_at`` at every rank, with the banker still
to be declared or fixed at each seat, including no-trump and kitty-flip trumps, at depths on and
off trick boundaries, for every published version and v7.  It is a separate file so the original
golden stays byte-identical; its own sha256 is pinned below.
"""
import json
from pathlib import Path

import pytest

GOLDEN = Path(__file__).parent / "data" / "encoder_bytes_golden.json"
SAMPLED = Path(__file__).parent / "data" / "encoder_bytes_golden_sampled.json"
#: the original golden exactly as the pre-change tree wrote it; extending coverage adds files
#: and never rewrites this one
GOLDEN_SHA256 = "8e7abf0462b2db51613996db1a65d69f79af0a731434cacf851078e7f8e9d060"


def _memory_surface(m, codes):
    o = m.o; suits = sorted({o.eff_suit(c) for c in codes})
    return {"seat": m.seat, "own": m.own_kitty_known, "played": sorted(m.played.items()),
            "played_by": {s: sorted(m.played_by[s].items()) for s in range(4)},
            "voids": {s: sorted(m.voids[s]) for s in range(4)},
            "pair_cap": {s: sorted(m.pair_cap[s].items()) for s in range(4)},
            "run_cap": {s: sorted(m.run_cap[s].items()) for s in range(4)},
            "known": sorted(m.known.items()), "unseen_ordered": list(m.unseen.items()),
            "is_boss": [m.is_boss(c) for c in codes], "pair_is_boss": [m.pair_is_boss(c) for c in codes],
            "points_left": [m.points_left(None)] + [m.points_left(s) for s in suits],
            "ruff_risk": [[m.ruff_risk(su, [s]) for su in suits] for s in range(4)]}


def _regenerate():
    import copy, hashlib, random
    import numpy as np
    from shengji.ai.memory import Memory
    from shengji.engine.cards import make_deck
    from shengji.engine.game import Game
    from shengji.rl.encode_versions import encode_obs
    g = json.loads(GOLDEN.read_text())
    codes = sorted(set(make_deck()))

    def surface(m):
        return _memory_surface(m, codes)
    rows = []
    n = g["digest_hex_chars"]
    traces = [json.loads(line) for line in GOLDEN.with_name("encoder_golden_actions.jsonl").read_text().splitlines()]
    assert [trace["seed"] for trace in traces] == g["seeds"]
    for trace in traces:
        sd = trace["seed"]
        gm = Game(random.Random(sd)); rnd = gm.start_round()
        while rnd.phase == "deal": rnd.deal_next()
        for seat, cards in trace["declare"]:
            rnd.declare(seat, cards)
        rnd.finalize_declare(); rnd.bury(rnd.banker, trace["bury"])
        plays = 0
        for d in g["depths"]:
            while plays < d and rnd.phase == "play":
                rnd.play(rnd.turn, trace["plays"][plays]); plays += 1
            snap = copy.deepcopy(rnd); rec = {"seed": sd, "depth": d, "banker": snap.banker}
            for seat in range(4):
                for v in g["versions"]:
                    x = np.asarray(encode_obs(snap, seat, version=v), dtype=np.float32)
                    rec[f"v{v}_s{seat}"] = hashlib.sha256(x.tobytes()).hexdigest()[:n]
                for own in (0, 1):
                    j = json.dumps(surface(Memory(snap, seat, own_kitty=bool(own))), sort_keys=True, separators=(",", ":"))
                    rec[f"mem_s{seat}_own{own}"] = hashlib.sha256(j.encode()).hexdigest()[:n]
            rows.append(rec)
    return g, rows


def test_encoder_bytes_and_memory_surface_match_the_pre_change_golden():
    g, rows = _regenerate()
    assert len(rows) == len(g["rows"]) == len(g["seeds"]) * len(g["depths"])
    bad = [(a["seed"], a["depth"], k) for a, b in zip(g["rows"], rows) for k in a if a[k] != b[k]]
    assert not bad, f"{len(bad)} digest(s) differ from the pre-change golden, first: {bad[:5]}"


def test_pinned_source_digests_are_the_pre_change_ones_and_the_two_tables_agree():
    from shengji.ai import cwv_policy
    from shengji.train import cwv_data
    assert cwv_data.PUBLISHED_SOURCE_SHA256 == cwv_policy.PUBLISHED_SOURCE_SHA256
    assert set(cwv_data.PUBLISHED_SOURCE_SHA256) == {"memory", "encode", "encode_versions"}
    for digest in cwv_data.PUBLISHED_SOURCE_SHA256.values():
        assert len(digest) == 64 and int(digest, 16) >= 0


#: Computed from a pristine origin/main checkout (6c7380a6) by the same functions; generated,
#: not typed.  Every identity that hashes memory.py / encode.py / encode_versions.py.
PRISTINE = {
    "public": "a55cba182152fa51f2d304fb1b9adb02b6e23f4073f7bad37fe2d6ca1ab31afa",
    "transitive_v1": "56b8f92435b22a57712a4e59b1d3d9fc6639fd613ec2a54da5ec730e171d1d25",
    "transitive_v2": "56b8f92435b22a57712a4e59b1d3d9fc6639fd613ec2a54da5ec730e171d1d25",
    "transitive_v4": "3f341058054c67624eeb8c8e8ef5dc4b94edb1ebb4f9edec238d70b9a206d2d5",
    "transitive_v5": "d73b78fe1fa84d9464cff93ca6faee80e57fdc71ac06894960db8ae5d78cc743",
    "transitive_v6": "79427b8165fade30d790fa6ca8d5adc807757f233cc773377cae285d2ca7c942",
    "cwv_v1": "f0bb58e948b221a16924af512726792cdbe91d2d065b377d50b362ad91e2e523",
    "cwv_v2": "a56679bbd1709a5def52dcb7ee0a2879b760661f8d34556609849dfd09e17fa4",
    "cwv_v4": "d99e7836cc4c89be09a8b1f0c7aa05d8311cfadbe06de7bd525626296f5f1781",
    "cwv_v5": "1543ea186e2ff9183212bc3c7654c92e15d8bca025a98cc987232a3979d2601b",
    "cwv_v6": "1aad1754065924ac5ebe4d1f5616c21bb13882e8f158a599e4e8d129fadf0316",
}


BEFORE_DECLARATIONS_CWV = {
    1: "ba85c03614c87738abb46f64d021582a32819b7fa7b63b71cb69d66b5da5f83b",
    2: "9dd202bddaf1c15a6a967982b21102aa2b435b13c2e7b77eb2950041f2a2fe35",
    4: "fdfbb381bab4756a44fade66dcb317ce63ff4668867af4e04dbfc85e975d3c2a",
    5: "9b285c3c7716e6adf48f8051b1677bcc1135b9d0bf897bee0becbfe52e9afd77",
    6: "d9d1c527904d85bf7b8d670d4024147ce1824d3196aab6a5b9aad6b3e7332bae",
    7: "6a7e63cab0e77cb320c225a3a4727bbb7275397d92434da689598258fd4a8b46",
}


CURRENT_CWV = {
    1: "412da354a8eced056d6aaf5c7f8ff1674239e0c6169e6a895afafdd6ce53029b",
    2: "ff1f2cb83ea415ffa18c220f861553855558a12de658ed1fa7a164e20bb3d0b7",
    4: "f9e16af58fff0f8c4ae2f2092f6808726e9fea893804224bb8230ac27a1ce427",
    5: "f65eb8259302c4da0e831a2520b57b0c2ded99bf2592f717246f3d06acb57fdf",
    6: "9daa1fd3b1bb7acba6832c7906454735ebeeb21745ca74101c0370dd45017e8c",
    7: "e39f0d789ffee32c3d38c779ea6e1e49fd76ae9d7d584d1f8bf05becc1ba13e8",
}


@pytest.mark.parametrize("version", CURRENT_CWV)
def test_cwv_identity_accepts_the_pre_declaration_history_revision(version):
    from shengji.ai.cwv_policy import afterstate_encoder_identity, verify_checkpoint_identity

    assert afterstate_encoder_identity(version)["implementation_sha256"] == CURRENT_CWV[version]
    previous = BEFORE_DECLARATIONS_CWV[version]
    assert verify_checkpoint_identity({
        "encoder": {"enc_version": version, "implementation_sha256": previous},
    }) == previous


@pytest.mark.parametrize("version", [1, 2, 4, 5, 6])
def test_identity_pins_and_named_round_migration(version):
    """Public identities stay frozen; CWV moves only by the reviewed round migration."""
    from shengji.ai.cwv_encoder_compat import round_notice_identity
    from shengji.ai.cwv_policy import afterstate_encoder_identity, local_encoder_identity
    from shengji.rl import encoder_identity
    from shengji.rl.encode import ENCODER_IMPLEMENTATION_SHA256
    from shengji.train import data
    from shengji.train.cwv_data import cwv_encoder_identity
    cwv = CURRENT_CWV[version]
    current = cwv_encoder_identity(version)
    assert current["implementation_sha256"] == cwv
    assert afterstate_encoder_identity(version)["implementation_sha256"] == cwv
    assert local_encoder_identity(version)["implementation_sha256"] == cwv
    assert current["source_sha256s"]["round"] == (
        "089fe1c8e13013e3945c2323467eb012d933c708e9df74c2199ed2f882f4af0b")
    if version == 6:
        # The differential harness cannot prove v6; don't silently extend it.
        assert round_notice_identity(current) is None
    else:
        assert round_notice_identity(current) == PRISTINE[f"cwv_v{version}"]
    assert encoder_identity.encoder_contract(version)["implementation_sha256"] == PRISTINE[f"transitive_v{version}"]
    assert ENCODER_IMPLEMENTATION_SHA256 == PRISTINE["public"]
    ident = data.encoder_identity(version)
    assert ident["implementation_sha256"] == PRISTINE["public"]
    assert ident["transitive"]["implementation_sha256"] == PRISTINE[f"transitive_v{version}"]
    assert data.encoder_cache_key(version) == f"v{version}-{PRISTINE['public'][:12]}"


def test_the_source_pin_is_one_table_everywhere():
    from shengji.ai import cwv_policy
    from shengji.rl import encode
    from shengji.train import cwv_data
    assert encode.PUBLISHED_SOURCE_SHA256 == cwv_data.PUBLISHED_SOURCE_SHA256 == cwv_policy.PUBLISHED_SOURCE_SHA256


def test_an_archived_public_head_checkpoint_still_passes_both_public_head_gates(tmp_path):
    """Codex, #499 review: the first pin covered the CWV identity only, and train_v0.load_checkpoint
    refused an archived public head ("checkpoint encoder a55cba182152 differs from the current
    encoder 1cbcacabb4dd").  A checkpoint carrying the PRE-CHANGE public identity must load
    through train_v0.load_checkpoint and cwv_eval.load_public_head."""
    import torch
    from shengji.train import train_v0
    from shengji.train.cwv_eval import load_public_head
    from shengji.train.train_v0 import ValuePriorNet
    cfg = train_v0.build_config(data=["never-opened"], hidden=8, encoder_version=2)
    population = train_v0.fit_population({"deal:a": "train", "deal:b": "val", "deal:c": "test"}, stores=[])
    path = tmp_path / "archived-public-v2.pt"
    train_v0.save_checkpoint(path, ValuePriorNet(cfg["arch"]), config=cfg, epoch=1, selection={},
                             baselines={}, calibration=None, split={}, population=population)
    payload = torch.load(path, map_location="cpu", weights_only=False)
    # what an archived checkpoint carries: the pre-change public identity, verbatim
    assert payload["encoder"]["implementation_sha256"] == PRISTINE["public"]
    payload["encoder"] = {**payload["encoder"], "implementation_sha256": PRISTINE["public"],
                          "enc_version": 2, "transitive": {"implementation_sha256": PRISTINE["transitive_v2"]}}
    torch.save(payload, path)
    train_v0.load_checkpoint(path, torch.device("cpu"))
    load_public_head(str(path), "cpu")


def _sampled_round(state):
    """The play-phase round one entry of the sampled golden names.

    ``start`` "first" is ``Game.start_round`` on a fresh game (rank 2, banker to be declared);
    "at" is ``start_round_at(rank, banker)``, a later round's deal.  ``declare`` "smart" lets
    SmartBot declare, "nt" declares the first joker pair at the table (seat order, big jokers
    first), "none" declares nothing so the trump is flipped from the kitty."""
    import random
    from shengji.ai.smart import SmartBot
    from shengji.engine.game import Game
    from shengji.harvest.trajectory import start_round_at
    game = Game(random.Random(state["seed"]))
    rnd = (game.start_round() if state["start"] == "first"
           else start_round_at(game, state["rank"], state["banker"]))
    while rnd.phase == "deal":
        rnd.deal_next()
    bot = SmartBot()
    if state["declare"] == "smart":
        for s in range(4):
            cards = bot.decide_declare(rnd, s, final=True)
            if cards:
                rnd.declare(s, cards)
    elif state["declare"] == "nt":
        pairs = [(s, [j, j]) for j in ("BJ", "LJ") for s in range(4) if rnd.hands[s].count(j) >= 2]
        assert pairs, f"seed {state['seed']} deals no joker pair"
        rnd.declare(*pairs[0])
    else:
        assert state["declare"] == "none"
    rnd.finalize_declare()
    rnd.bury(rnd.banker, bot.decide_bury(rnd, rnd.banker))
    assert rnd.trump_rank == (state["rank"] if state["start"] == "at" else "2")
    if state["start"] == "at" and state["banker"] is not None:
        assert rnd.banker == state["banker"]
    if state["declare"] == "nt":
        assert rnd.trump_is_nt
    return rnd, bot


def _regenerate_sampled(spec):
    """Rows of the sampled golden: per state and depth, every seat's encoder digest at every
    listed version and its Memory surface digest (the same digests the original golden takes)."""
    import copy, hashlib
    import numpy as np
    from shengji.ai.memory import Memory
    from shengji.engine.cards import make_deck
    from shengji.rl.encode_versions import encode_obs
    codes = sorted(set(make_deck()))
    n = spec["digest_hex_chars"]
    rows = []
    for index, state in enumerate(spec["states"]):
        rnd, bot = _sampled_round(state)
        plays = 0
        for depth in spec["depths"]:
            while plays < depth and rnd.phase == "play":
                rnd.play(rnd.turn, bot.decide_play(rnd, rnd.turn)); plays += 1
            snap = copy.deepcopy(rnd)
            rec = {"state": index, "depth": depth, "plays": plays, "banker": snap.banker,
                   "turn": snap.turn, "rank": snap.trump_rank,
                   "trump": "NT" if snap.trump_is_nt else snap.trump_suit,
                   "boundary": bool(snap.phase == "play" and not snap.trick.plays)}
            for seat in range(4):
                for v in spec["versions"]:
                    x = np.asarray(encode_obs(snap, seat, version=v), dtype=np.float32)
                    rec[f"v{v}_s{seat}"] = hashlib.sha256(x.tobytes()).hexdigest()[:n]
                for own in (0, 1):
                    j = json.dumps(_memory_surface(Memory(snap, seat, own_kitty=bool(own)), codes),
                                   sort_keys=True, separators=(",", ":"))
                    rec[f"mem_s{seat}_own{own}"] = hashlib.sha256(j.encode()).hexdigest()[:n]
            rows.append(rec)
    return rows


def test_the_original_golden_is_byte_identical():
    """Coverage grows by adding golden files; the pre-change tree's file is never rewritten."""
    import hashlib
    assert hashlib.sha256(GOLDEN.read_bytes()).hexdigest() == GOLDEN_SHA256


def test_the_sampled_states_cover_what_the_original_sample_cannot():
    from shengji.engine.cards import RANKS, SUITS
    spec = json.loads(SAMPLED.read_text())
    assert spec["schema"] == "shengji-encoder-bytes-golden-sampled-v1"
    rows = spec["rows"]
    assert len(rows) == len(spec["states"]) * len(spec["depths"])
    later = [s for s in spec["states"] if s["start"] == "at"]
    assert {s["rank"] for s in later} == set(RANKS), "every trump rank"
    assert {s["banker"] for s in later} == {None, 0, 1, 2, 3}, "declared and every fixed banker"
    assert {s["declare"] for s in spec["states"]} == {"smart", "nt", "none"}
    assert any(s["start"] == "first" for s in spec["states"])
    assert {r["trump"] for r in rows} >= {"NT", *SUITS}, "no-trump and every suit as trump"
    assert {r["rank"] for r in rows} == set(RANKS)
    assert any(r["boundary"] for r in rows) and any(not r["boundary"] for r in rows)
    assert set(spec["versions"]) == {2, 4, 5, 6, 7}


def test_encoder_bytes_and_memory_surface_match_the_sampled_golden():
    spec = json.loads(SAMPLED.read_text())
    rows = _regenerate_sampled(spec)
    assert len(rows) == len(spec["rows"])
    bad = [(a["state"], a["depth"], k) for a, b in zip(spec["rows"], rows)
           for k in a if a[k] != b[k]]
    assert not bad, f"{len(bad)} value(s) differ from the sampled golden, first: {bad[:5]}"

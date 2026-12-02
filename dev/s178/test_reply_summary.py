import json

import pytest

from dev.s178 import reply_inventory as inventory, reply_summary as summary


@pytest.fixture
def side(monkeypatch, request):
    from shengji.ai.heuristic import HeuristicBot
    from shengji.harvest.legal import enumerate_legal

    class Bot(HeuristicBot):
        def decide_play(self, rnd, seat):
            cards = super().decide_play(rnd, seat)
            self.last_decision_record = dict(
                schema="pv-search-decision-v1", played=cards, work_complete=True, worlds=64, admitted=[cards],
                leaf_greedy_finish_applied=True, leaf_greedy_uncached_leaves=0,
                unified={"reply_left": 0, "value_left": 0},
            )
            if getattr(request, "param", None) == "skips" and len(rnd.trick.plays) == 2:
                record = self.last_decision_record
                if len(rnd.history) == 1:
                    record["single_candidate_fast"] = True
                if max(map(len, rnd.hands)) <= 7:
                    legal = enumerate_legal(rnd, seat, cap=4000)
                    other = next((action for action in legal.actions if sorted(action) != sorted(cards)), None)
                    if other is not None:
                        record.update(leaf_greedy_finish_exact_skipped=True, admitted=[cards, other])
            return cards

    from shengji import releases
    pin = releases.load(55)["env"]["SHENGJI_PV_UNIFIED_SHA256"]
    monkeypatch.setattr(inventory, "_capture_source", lambda env: dict(git_head="a" * 40, clean=True, unified_sha256=pin))

    class Side:
        env = {}

        def make(self, seed):
            return Bot()

    def measure(side, rnd, make_bot, control):
        hand_sizes = [len(hand) for hand in rnd.hands]
        dd = dict(unavailable=inventory.DD_OUT_OF_SCOPE, unavailable_kind="hand_size")
        if max(hand_sizes) <= inventory.census.DD_MAX_CARDS:
            dd = dict(best=1, legal=1, nodes=1, served_regret=0, swap_regret=0)
        served = list(control[0])
        return dict(
            seat=rnd.turn, release=55, hand_sizes=hand_sizes, worlds=64, root_legal=1,
            admitted=[served], unified_package="e2951d35",
            replies=dict(total=64, nonforced=0, rank_five_available=0, unique_heuristic_additions=0,
                         distinct_replacements=0, heuristic_additions_chosen=0, replies_changed=0,
                         evaluated_per_arm=0, mean_rt4_level_delta_on_additions=None),
            root=dict(served=served, swap=served, changed=False, served_rt4_means=[0], swap_rt4_means=[0], dd=dd),
            seconds=dict(served_traced=1, swap_traced=2, extra_traced=1, rank_five_inside_swap=0),
        )

    monkeypatch.setattr(inventory, "_measure_root", measure)
    return Side()


@pytest.fixture
def fixture(side):
    return [inventory.play_deal(seed, 8, side) for seed in (8, 9)]


def test_inventory_output_to_cli_summary(side, tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(inventory.census, "served_env", lambda inputs: {})
    monkeypatch.setattr(inventory.census, "Side", lambda env: side)
    paths = []
    for seed in (8, 9):
        path = tmp_path / f"{seed}.json"
        monkeypatch.setattr("sys.argv", [
            "reply_inventory", "--seed0", "8", "--deal-seed", str(seed), "--output", str(path),
        ])
        inventory.main()
        paths.append(path)
    fixture = [json.loads(path.read_text()) for path in paths]
    monkeypatch.setattr("sys.argv", ["reply_summary", "--seed0", "8", "--deals", "2", *map(str, paths)])
    assert summary.main() == 0
    result = json.loads(capsys.readouterr().out)
    assert {deal["round_kind"] for deal in fixture} == {"first", "fixed_banker"}
    assert result["status"] == "FIXTURE"
    assert result["coverage"].get("invalid", 0) == 0
    for actual, expected in zip(result["per_deal"], fixture, strict=True):
        assert actual["coverage"] == expected["coverage"]
        assert actual["root_changes"] == 0
        assert actual["zero_addition_roots"] == actual["coverage"]["measured"]
        assert actual["trace_extra_seconds_diagnostic"] == actual["coverage"]["measured"]
        assert actual["invalid"] == []
        assert actual["double_dummy"]["available"] > 0
        dd = actual["double_dummy"]
        assert dd["unavailable"] == dd["unavailable_by_kind"]["hand_size"] > 0
        assert dd["unavailable_by_kind"]["legal_listing"] == dd["unavailable_by_kind"]["solver"] == 0
    assert result["double_dummy"]["mean_regret_delta"] == 0


@pytest.mark.parametrize("fault, match", [
    ("seed", "unexpected deal schema or seed"),
    ("banker", "banker differs"),
    ("terminal", "terminal outcome"),
    ("missing_root", "zip"),
    ("coverage", "declared coverage"),
    ("order", "root coverage differs"),
    ("extra_move", "terminal outcome"),
    ("played", "served decision"),
    ("package", "served decision"),
    ("duplicate", "served decision"),
    ("counts", "paired reply counts"),
    ("timing", "paired trace timing"),
])
def test_rejects_malformed_deals(fixture, fault, match):
    first, _ = fixture
    row = next(row for row in first["roots"] if row["status"] == "measured")
    comparison = row["comparison"]
    if fault == "seed":
        first["seed"] += 1
    elif fault == "banker":
        first["banker"] = (first["banker"] + 1) % 4
    elif fault == "terminal":
        first["level_change"] += 1
    elif fault == "missing_root":
        first["roots"].pop()
    elif fault == "coverage":
        first["coverage"]["invalid"] = 1
    elif fault == "order":
        row["ply"] += 1
    elif fault == "extra_move":
        first["moves"].append(None)
    elif fault == "played":
        comparison["root"]["served"] = ["invalid"]
    elif fault == "package":
        comparison["unified_package"] = "bad"
    elif fault == "duplicate":
        comparison["admitted"] *= 2
        comparison["root_legal"] = 2
    elif fault == "counts":
        comparison["replies"]["distinct_replacements"] = 1
    elif fault == "timing":
        comparison["seconds"]["extra_traced"] = 4
    with pytest.raises(ValueError, match=match):
        summary.summarize(fixture, 8, 2)


def test_refuses_missing_or_extra_deals(fixture):
    with pytest.raises(ValueError, match="zip"):
        summary.summarize(fixture[:1], 8, 2)
    with pytest.raises(ValueError, match="zip"):
        summary.summarize(fixture, 8, 1)



def test_invalid_coverage_withholds_comparison_metrics(fixture, tmp_path, capsys, monkeypatch):
    first, second = fixture
    row = next(row for row in second["roots"] if row["status"] == "measured")
    row.update(status="invalid", reason="trace mismatch")
    del row["comparison"]
    second["coverage"]["invalid"] = 1
    second["coverage"]["measured"] -= 1
    # The fault ceiling is applied across all deals before reading paired prices.
    next(row for row in first["roots"] if row["status"] == "measured")["comparison"] = {}
    paths = [tmp_path / f"{deal['seed']}.json" for deal in fixture]
    for path, deal in zip(paths, fixture, strict=True):
        path.write_text(json.dumps(deal))
    monkeypatch.setattr("sys.argv", ["reply_summary", "--seed0", "8", "--deals", "2", *map(str, paths)])
    assert summary.main() == 1
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "INVALID"
    assert result["coverage"]["invalid"] == 1
    assert set(result) == {"schema", "seed0", "deals", "status", "coverage", "per_deal", "source"}
    assert result["per_deal"][1]["invalid"] == [{"ply": row["ply"], "reason": "trace mismatch"}]
    assert all(set(deal) == {"seed", "coverage", "invalid", "capture_seconds"} for deal in result["per_deal"])

@pytest.mark.parametrize("key,value", [("git_head", "b" * 40), ("clean", False), ("unified_sha256", "0" * 64)])
def test_refuses_different_source_even_without_measured_roots(fixture, key, value):
    second = fixture[1]
    for row in second["roots"]:
        if row["status"] == "measured":
            row.pop("comparison")
            row["status"] = "skipped_single_candidate"
    second["coverage"]["skipped_single_candidate"] = second["coverage"].pop("measured")
    second["source"][key] = value
    with pytest.raises(ValueError, match="source"):
        summary.summarize(fixture, 8, 2)


def test_illegal_bury_is_corruption(fixture, tmp_path, monkeypatch, capsys):
    deal = fixture[0]
    next(move for move in deal["moves"] if move[0] == "bury")[-1] = "H2"
    path = tmp_path / "8.json"
    path.write_text(json.dumps(deal))
    monkeypatch.setattr("sys.argv", ["summary", "--seed0", "8", "--deals", "1", str(path)])
    with pytest.raises(SystemExit) as failure:
        summary.main()
    assert failure.value.code == 2
    assert "REFUSED: seed 8:" in capsys.readouterr().err


@pytest.mark.parametrize("side", ["skips"], indirect=True)
def test_skip_witness_rejects_relabelled_and_impossible_roots(fixture):
    import copy

    deal = fixture[0]
    clean = summary.summarize([deal], 8, 1)
    assert clean["coverage"]["skipped_exact"] > 0
    assert clean["coverage"]["skipped_single_candidate"] == 1

    def relabel(tape, row, status):
        tape["coverage"][row["status"]] -= 1
        if tape["coverage"][row["status"]] == 0:
            del tape["coverage"][row["status"]]
        tape["coverage"][status] += 1
        row["status"] = status

    relabelled = copy.deepcopy(deal)
    root = next(row for row in relabelled["roots"] if row["status"] == "skipped_exact")
    relabel(relabelled, root, "skipped_single_candidate")
    with pytest.raises(ValueError, match="status disagrees with the selection witness"):
        summary.summarize([relabelled], 8, 1)

    demoted = copy.deepcopy(deal)
    root = next(row for row in demoted["roots"] if row["status"] == "measured")
    relabel(demoted, root, "skipped_exact")
    root.pop("comparison")
    with pytest.raises(ValueError, match="status disagrees with the selection witness"):
        summary.summarize([demoted], 8, 1)

    root["selection"].update(exact_skipped=True, admitted=2)
    with pytest.raises(ValueError, match="replayed hand bound"):
        summary.summarize([demoted], 8, 1)


def test_dd_unavailability_has_a_producer_reason_and_matches_hand_scope(fixture):
    deal = fixture[0]
    dd = next(row["comparison"]["root"] for row in deal["roots"]
              if row["status"] == "measured" and "served_regret" in row["comparison"]["root"]["dd"])
    dd["dd"] = {"unavailable": "missing result"}
    with pytest.raises(ValueError, match="invalid double-dummy availability"):
        summary.summarize([deal], 8, 1)

    dd["dd"] = {"unavailable": inventory.DD_OUT_OF_SCOPE, "unavailable_kind": "hand_size"}
    with pytest.raises(ValueError, match="hand scope differs"):
        summary.summarize([deal], 8, 1)

    dd["dd"] = {"unavailable": "ExactFollowRefusal: node budget exceeded", "unavailable_kind": "solver"}
    result = summary.summarize([deal], 8, 1)
    assert result["double_dummy"]["unavailable_by_kind"]["solver"] == 1
    assert result["per_deal"][0]["double_dummy"]["unavailable_by_kind"]["solver"] == 1


@pytest.mark.parametrize("kind,reason", [
    ("solver", "NodeLimit: exceeded"),
    ("legal_listing", inventory.DD_LEGAL_INCOMPLETE),
])
def test_population_dd_gate_preserves_coverage_and_withholds_prices(
    fixture, kind, reason, monkeypatch, tmp_path, capsys,
):
    monkeypatch.setattr(summary, "INVENTORY_DEALS", 2)
    complete = summary.summarize(fixture, 8, 2)
    assert complete["status"] == "COMPLETE"
    assert complete["double_dummy"]["unavailable_by_kind"]["hand_size"] > 0

    first = fixture[0]
    measurement = next(row["comparison"]["root"] for row in first["roots"]
                       if row["status"] == "measured" and "served_regret" in row["comparison"]["root"]["dd"])
    measurement["dd"] = dict(unavailable=reason, unavailable_kind=kind)
    paths = []
    for deal in fixture:
        path = tmp_path / f"{deal['seed']}.json"
        path.write_text(json.dumps(deal))
        paths.append(str(path))

    def unexpected_pricing(*args):
        pytest.fail("population pricing ran before the DD coverage gate")

    monkeypatch.setattr(summary, "_price_deal", unexpected_pricing)
    monkeypatch.setattr("sys.argv", ["summary", "--seed0", "8", "--deals", "2", *paths])
    assert summary.main() == 1
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "INVALID"
    assert result["invalid_reason"] == "in-scope double-dummy failures"
    assert result["coverage"] == complete["coverage"]
    assert result["double_dummy"] == {
        "available": complete["double_dummy"]["available"] - 1,
        "unavailable": complete["double_dummy"]["unavailable"] + 1,
        "unavailable_by_kind": {**complete["double_dummy"]["unavailable_by_kind"], kind: 1},
    }
    assert set(result) == {
        "schema", "seed0", "deals", "coverage", "source", "status", "invalid_reason", "double_dummy", "per_deal",
    }
    assert [deal["double_dummy"]["unavailable_by_kind"][kind] for deal in result["per_deal"]] == [1, 0]
    for deal in result["per_deal"]:
        assert set(deal) == {"seed", "coverage", "invalid", "capture_seconds", "double_dummy"}
        assert set(deal["double_dummy"]) == {"available", "unavailable", "unavailable_by_kind"}


def test_historical_v2_reads_only_as_fixture(fixture):
    deal = fixture[0]
    deal["schema"] = summary.LEGACY_DEAL_SCHEMA
    for row in deal["roots"]:
        row.pop("selection", None)
        if row["status"] == "measured":
            row["comparison"]["root"]["dd"].pop("unavailable_kind", None)
    result = summary.summarize([deal], 8, 1)
    assert result["status"] == "FIXTURE"
    assert result["double_dummy"]["unavailable_by_kind"]["hand_size"] > 0
    with pytest.raises(ValueError, match="population read requires selection witnesses"):
        summary.summarize([deal], 8, 200)
    with pytest.raises(ValueError, match="mixed capture schemas"):
        summary.summarize(fixture, 8, 2)

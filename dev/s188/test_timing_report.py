import pytest

from dev.s188 import timing_report as report


HOST = "Jerrys-Mac-mini.local"


def row(head):
    kitty = list("12345678")
    calls = [dict(site="declare", seat=i % 4, final=i >= 100, admitted=i in (3, 7),
                  scored_rows=64 if i in (3, 7) else 0, elapsed_ns=(i + 1) * 1000000, choice=[])
             for i in range(104)]
    calls.append(dict(site="bury", seat=1, final=False, admitted=True, scored_rows=128, elapsed_ns=1000, choice=kitty))
    start = 1 if head.startswith("a") else 5
    return dict(run_id="fixture", start_ns=start, end_ns=start+1, load_start=[2, 1, 3], load_end=[2, 3, 4],
                schema="s188-site-timing-v1", host=HOST, source_head=head, seed=4, index=0, decisions=calls,
                outcome=dict(banker=1, kitty=kitty, trump_rank="2", trump_suit="S"))


def read(a, b, count=1):
    return report.summarize(a, b, host=HOST, base_head="a"*40, candidate_head="b"*40, count=count, seed0=4, run_id="fixture")


def test_counts_admitted_calls_only():
    a, b = row("a"*40), row("b"*40)
    b["decisions"][3]["elapsed_ns"] = 6000000
    data = read([a], [b])["timing"]
    assert data["base"]["declare"]["calls"] == 2
    assert data["base"]["declare"]["median"] == pytest.approx(.006)
    assert data["candidate"]["declare"]["median"] == pytest.approx(.007)
    assert data["candidate"]["bury"]["p99"] == pytest.approx(.000001)
    with pytest.raises(ValueError):
        read([a], [b], count=2)


@pytest.mark.parametrize("field,value", [("seat", 2), ("elapsed_ns", 0), ("admitted", False),
                                        ("scored_rows", 63), ("choice", ["S2"])])
def test_invalid_or_unmatched_calls(field, value):
    a, b = row("a"*40), row("b"*40)
    b["decisions"][7][field] = value
    with pytest.raises(ValueError):
        read([a], [b])


@pytest.mark.parametrize("field,value", [("host", "other"), ("source_head", "a"*40), ("index", 1), ("seed", 6)])
def test_refuse_wrong_capture(field, value):
    a, b = row("a"*40), row("b"*40)
    b[field] = value
    with pytest.raises(ValueError):
        read([a], [b])


def cohort(host, candidate_bury=2000, candidate_declare=None):
    tapes = []
    for arm, head in enumerate(("a"*40, "b"*40)):
        tape = []
        for i in range(160):
            entry = row(head)
            block, offset = divmod(i, 8)
            first = arm == block % 2
            start = 10 * (16 * block + (0 if first else 8) + offset) + 1
            entry.update(host=host, index=i, seed=4+i, start_ns=start, end_ns=start+5)
            if arm:
                entry["decisions"][-1]["elapsed_ns"] = candidate_bury
                if candidate_declare is not None:
                    for call in entry["decisions"][:-1]:
                        call["elapsed_ns"] = candidate_declare
            tape.append(entry)
        tapes.append(tape)
    return tapes


@pytest.mark.parametrize("host,bury,declare,verdict", [
    (HOST, 1000, None, "PASS"),
    (HOST, 610000000, None, "FAIL"),
    ("Jerrys-Mac-Studio.local", 1000, None, "FAIL"),
    ("Jerrys-Mac-Studio.local", 1000, 3000000, "PASS"),
])
def test_host_bars_require_full_balanced_cohort(host, bury, declare, verdict):
    tapes = cohort(host, bury, declare)
    data = report.summarize(*tapes, host=host, base_head="a"*40, candidate_head="b"*40,
                            seed0=4, count=160, run_id="fixture")
    assert data["verdict"] == verdict


def test_load_spike_and_misaligned_blocks():
    a, b = cohort(HOST)
    a[12]["load_end"][0] = 7
    assert read(a, b, 160)["verdict"] == "INVALID_LOAD"
    a[8]["start_ns"], b[8]["start_ns"] = b[8]["start_ns"], a[8]["start_ns"]
    a[8]["end_ns"], b[8]["end_ns"] = b[8]["end_ns"], a[8]["end_ns"]
    with pytest.raises(ValueError, match="block order"):
        read(a, b, 160)


def test_mixed_run_overlap_and_small_sample():
    a, b = row("a"*40), row("b"*40)
    assert read([a], [b])["verdict"] == "FIXTURE"
    b["run_id"] = "different"
    with pytest.raises(ValueError, match="mixed runs"):
        read([a], [b])
    b["run_id"], b["start_ns"] = "fixture", 1
    with pytest.raises(ValueError, match="overlapping"):
        read([a], [b])

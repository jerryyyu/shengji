import pytest

from dev.s188 import timing_report as report


HOST = "Jerrys-Mac-mini.local"


def row(head):
    kitty = list("12345678")
    calls = [dict(site="declare", seat=i % 4, final=i >= 100, admitted=i in (3, 7),
                  scored_rows=64 if i in (3, 7) else 0, elapsed_ns=(i + 1) * 1000000, choice=[])
             for i in range(104)]
    calls.append(dict(site="bury", seat=1, final=False, admitted=True, scored_rows=128, elapsed_ns=1000, choice=kitty))
    return dict(schema="s188-site-timing-v1", host=HOST, source_head=head, seed=4, index=0, decisions=calls,
                outcome=dict(banker=1, kitty=kitty, trump_rank="2", trump_suit="S"))


def read(a, b, count=1):
    return report.summarize(a, b, host=HOST, base_head="a"*40, candidate_head="b"*40, count=count, seed0=4)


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

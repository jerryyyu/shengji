"""#676 strategy D: policy rows tag the exploration draws that beat the shortlist.  The
tags are additive.

What the flag literally counts (``policy_prior.explore_tags_of``):
  0  no ballot slot is a member of the record's ``exploration.added``;
  1  a draw is in the ballot but no draw holds a FINITE value strictly above the best
     finite non-draw value (ties, a draw the search did not value, a ballot whose
     non-draw side has no values, and plain losses);
  2  a draw holds the strictly highest search value in the ballot ("beat the shortlist"),
     with ``explore_margin`` = that value minus the best non-draw value (NaN otherwise).

Witnesses: the tag on hand-built records; the chunk arrays and manifest counts; the
composer's tag-preserving joins and refusals.
"""
from __future__ import annotations

import hashlib
import json
import math

import numpy as np
import pytest

from shengji.train import policy_prior as pp
from tests.trajectory_fixtures import store_dir, other_dir, records  # noqa: F401

NAN = float("nan")


# ------------------------------------------------------------------ the tag on hand-built records

def test_flag_0_without_a_draw_in_the_ballot():
    ballot = [["S3"], ["S7"], ["SA"]]
    assert pp.explore_tags_of(ballot, [1.0, 2.0, 3.0], []) == (0, pytest.approx(NAN, nan_ok=True))
    # a draw the record names but the ballot does not carry is not "in the ballot"
    flag, margin = pp.explore_tags_of(ballot, [1.0, 2.0, 3.0], [["HK"]])
    assert flag == 0 and math.isnan(margin)


def test_flag_1_when_the_draw_is_in_the_ballot_but_does_not_beat_it():
    ballot = [["S3"], ["S7"], ["SA"]]
    # plain loss
    assert pp.explore_tags_of(ballot, [1.0, 2.0, 3.0], [["S7"]])[0] == 1
    # an exact tie is not a beat (the issue counts out-valued, strictly)
    assert pp.explore_tags_of(ballot, [1.0, 3.0, 3.0], [["S7"]])[0] == 1
    # the draw the search did not value cannot have beaten anything
    assert pp.explore_tags_of(ballot, [1.0, NAN, 3.0], [["S7"]])[0] == 1
    # a ballot whose non-draw side has no finite value cannot have BEEN beaten
    assert pp.explore_tags_of(ballot, [NAN, 5.0, NAN], [["S7"]])[0] == 1
    for means in ([1.0, 2.0, 3.0], [1.0, 3.0, 3.0], [1.0, NAN, 3.0], [NAN, 5.0, NAN]):
        assert math.isnan(pp.explore_tags_of(ballot, means, [["S7"]])[1])


def test_flag_2_with_the_margin_over_the_best_non_draw_value():
    ballot = [["S3", "S7"], ["S7", "S8"], ["S9", "SA"], ["SK", "SA"]]
    # the LAST two slots are the draws (the pv path appends them); the best draw wins by 0.133
    flag, margin = pp.explore_tags_of(ballot, [-1.0, -0.9, -0.95, -0.767], [["SA", "SK"], ["S9", "SA"]])
    assert flag == 2 and margin == pytest.approx(0.133)
    # membership is by action identity, not list position or card order
    flag, margin = pp.explore_tags_of(ballot, [-0.5, -0.9, -0.95, -0.767], [["S7", "S3"]])
    assert flag == 2 and margin == pytest.approx(0.267)
    # two draws, one of them the worst slot: the best draw still beats the shortlist
    flag, margin = pp.explore_tags_of(ballot, [0.0, 0.5, -9.0, 0.1], [["S7", "S8"], ["S9", "SA"]])
    assert flag == 2 and margin == pytest.approx(0.4)
    # the SHORTLIST is production_ballot: a draw production admitted on its own score is the
    # shortlist's candidate, so its win is not a miss (flag 0 when it was the only draw ...)
    production = [["S3", "S7"], ["S7", "S8"], ["S9", "SA"]]
    flag, margin = pp.explore_tags_of(ballot, [0.0, 0.5, -9.0, 0.1], [["S7", "S8"]], production=production)
    assert flag == 0 and math.isnan(margin)
    # (... and the other draw is measured against production's list, which includes it)
    flag, margin = pp.explore_tags_of(ballot, [0.0, 0.5, -9.0, 0.1], [["S7", "S8"], ["SA", "SK"]], production=production)
    assert flag == 1 and math.isnan(margin)
    flag, margin = pp.explore_tags_of(ballot, [0.0, 0.5, -9.0, 0.75], [["S7", "S8"], ["SA", "SK"]], production=production)
    assert flag == 2 and margin == pytest.approx(0.25)


def test_a_widened_non_draw_action_is_neither_production_nor_a_draw():
    """Codex HOLD on #684: with an explicit production_ballot the shortlist is EXACTLY that
    list.  Ballot S3/H3/C3 with means 0/2/1, exploration C3, production [S3]: H3 is a widened
    action (neither), so the draw C3 = 1 beats production's best S3 = 0 -> flag 2, margin 1."""
    ballot = [["S3"], ["H3"], ["C3"]]
    flag, margin = pp.explore_tags_of(ballot, [0.0, 2.0, 1.0], [["C3"]], production=[["S3"]])
    assert flag == 2 and margin == pytest.approx(1.0)
    # the widened action never counts on the draw side either: an unvalued production slot
    # cannot have been beaten even though H3 holds a value
    flag, margin = pp.explore_tags_of(ballot, [NAN, 2.0, 1.0], [["C3"]], production=[["S3"]])
    assert flag == 1 and math.isnan(margin)
    # without a production_ballot the fallback (ballot minus draws) still treats H3 as the shortlist's
    flag, margin = pp.explore_tags_of(ballot, [0.0, 2.0, 1.0], [["C3"]])
    assert flag == 1 and math.isnan(margin)
    # empty ballot entries (the ones ballot_tensors drops) are skipped, not counted as slots
    flag, margin = pp.explore_tags_of([[], ["S3"], ["S7"]], [99.0, 1.0, 2.0], [["S7"]])
    assert flag == 2 and margin == pytest.approx(1.0)


def test_tags_from_a_record_shaped_like_a_trajectory_decision():
    """The extractor's inputs: the raw ballot, the slot-aligned means it already builds, and
    ``exploration.added`` exactly as ``harvest.trajectory`` writes it."""
    rec = {"ballot": [["S3", "S7", "S8", "S9"], ["S3", "S7", "S8", "SK"], ["S3", "S7", "SA", "SK"]],
           "production_ballot": [["S3", "S7", "S8", "S9"], ["S3", "S7", "S8", "SK"]],
           "exploration": {"added": [["S3", "S7", "SA", "SK"]], "pool_count": 14, "rate": 0.1},
           "action_values": {"eligible_indices": [0, 1, 2], "means": [-0.99, -0.96, -0.80],
                             "perspective": "acting-team",
                             "units": "expected-signed-level-half-integer"}}
    from shengji.train.cwv_data import search_means_points
    idx, means, _units = search_means_points(rec)
    means_raw = [NAN] * len(rec["ballot"])
    for i, m in zip(idx, means):
        means_raw[i] = m
    flag, margin = pp.explore_tags_of(rec["ballot"], means_raw, rec["exploration"]["added"],
                                      production=rec["production_ballot"])
    assert flag == 2
    # the margin is on the SAME scale the row's vals carry (the points temperature scale)
    assert margin == pytest.approx(means_raw[2] - means_raw[1])
    # and a record without an exploration block is flag 0
    assert pp.explore_tags_of(rec["ballot"], means_raw, (rec.get("nothing") or {}).get("added") or [])[0] == 0


def test_tag_arrays_and_counts_read_rows_without_the_fields_as_zero():
    meta = [{"explore_flag": 2, "explore_margin": 0.25}, {"explore_flag": 1, "explore_margin": None},
            {}, {"explore_flag": 0, "explore_margin": None}]
    flag, margin = pp.explore_tag_arrays(meta)
    assert flag.dtype == np.int8 and margin.dtype == np.float32
    assert flag.tolist() == [2, 1, 0, 0]
    assert margin[0] == pytest.approx(0.25) and np.isnan(margin[1:]).all()
    assert pp.explore_flag_counts(flag) == {"0": 2, "1": 1, "2": 1}


# ------------------------------------------------------------------ chunks and manifest

def _meta_row(ballot, taken, key, flag=None, margin=None, means=None):
    m = {"ballot": ballot, "taken": taken, "deal": key[-4:], "deal_key": key,
         "means": means if means is not None else [NAN] * len(ballot), "units": pp.NO_SEARCH_VALUES}
    if flag is not None:
        m["explore_flag"] = flag
        m["explore_margin"] = margin
    return m


def _chunk_dir(tmp_path, rows, *, with_tags: bool, manifest_tags: bool | None = None):
    """A chunked extract of ``rows`` metadata; ``with_tags`` False writes the pre-#676 arrays only
    and omits the manifest keys (an old extract), unless ``manifest_tags`` overrides the latter."""
    d = tmp_path / ("tagged" if with_tags else "untagged"); d.mkdir()
    X = [np.zeros(pp.INPUT_DIM, np.float32) for _ in rows]
    Y = [np.zeros(54, np.float32) for _ in rows]
    chunk = pp._write_chunk(d, 0, X, Y, rows)
    if not with_tags:
        z = np.load(d / chunk["file"])
        arrays = {k: z[k] for k in z.files if k not in ("explore_flag", "explore_margin")}
        np.savez_compressed(d / chunk["file"], **arrays)
        chunk["sha256"] = hashlib.sha256(open(d / chunk["file"], "rb").read()).hexdigest()
        chunk.pop("explore_flag_counts")
    man = {"schema": pp.CHUNK_SCHEMA, "input_dim": pp.INPUT_DIM, "enc_version": 2, "rows": len(rows),
           "chunks": [chunk], "deals": chunk["deals"], "deal_key_schema": "shengji-value-deal-key-v1"}
    if with_tags if manifest_tags is None else manifest_tags:
        man["explore_tags"] = True
        man["explore_flag_counts"] = chunk.get("explore_flag_counts")
    json.dump(man, open(d / "manifest.json", "w"))
    return d


ROWS = [_meta_row([[0], [1]], [1], "deck:a", 2, 0.5), _meta_row([[0], [1]], [0], "deck:a", 1, None),
        _meta_row([[2]], [2], "deck:b", 0, None), _meta_row([[3], [4]], [4], "deck:b", 2, 0.125)]


def test_chunk_carries_the_tag_arrays_and_their_counts(tmp_path):
    d = _chunk_dir(tmp_path, ROWS, with_tags=True)
    z = np.load(d / "chunk-00000.npz")
    assert z["explore_flag"].dtype == np.int8 and z["explore_flag"].tolist() == [2, 1, 0, 2]
    assert z["explore_margin"].dtype == np.float32
    assert z["explore_margin"][[0, 3]].tolist() == pytest.approx([0.5, 0.125]) and np.isnan(z["explore_margin"][[1, 2]]).all()
    man = json.load(open(d / "manifest.json"))
    assert man["explore_tags"] is True and man["explore_flag_counts"] == {"0": 1, "1": 1, "2": 2}
    # the schema string did not move: an older reader keys on it
    assert man["schema"] == pp.CHUNK_SCHEMA == "shengji-policy-rows-chunked-v1"


def test_extract_on_a_real_store_writes_the_tags_and_the_manifest_counts_add_up(store_dir, tmp_path, monkeypatch):  # noqa: F811
    """The fixture store is generated with explore_rate 0.5 / explore_k 2, so draws exist."""
    out = tmp_path / "chunked"
    pp.extract(out, [str(store_dir)], lo=0.0, hi=1.01, thin=1.0, max_rows=400, workers=1, chunk_rows=64)
    man = json.load(open(out / "manifest.json"))
    assert man["explore_tags"] is True and man["explore_flag_names"] == {"0": "no_draw", "1": "draw_in_ballot", "2": "draw_beat_shortlist"}
    counts = man["explore_flag_counts"]
    assert sum(counts.values()) == man["rows"] and counts["1"] + counts["2"] > 0, counts
    per_chunk = {k: sum(c["explore_flag_counts"][k] for c in man["chunks"]) for k in ("0", "1", "2")}
    assert per_chunk == counts
    # the arrays agree with the counts and with the per-row rule re-run on the records
    flags = np.concatenate([np.load(out / c["file"])["explore_flag"] for c in man["chunks"]])
    margins = np.concatenate([np.load(out / c["file"])["explore_margin"] for c in man["chunks"]])
    assert pp.explore_flag_counts(flags) == counts
    assert np.isfinite(margins[flags == 2]).all() and (margins[flags == 2] > 0).all()
    assert np.isnan(margins[flags < 2]).all()
    # the single-file extract writes the same per-row fields and the summary counts
    flat = tmp_path / "flat"
    summary = pp.extract(flat, [str(store_dir)], lo=0.0, hi=1.01, thin=1.0, max_rows=400, workers=1)
    assert summary["explore_tags"] is True and summary["explore_flag_counts"] == counts
    # Differential producer-to-consumer witness against the previous eager map.
    def eager(ex, args, workers):
        yield from ex.map(pp._shard_rows, args, chunksize=4)
    monkeypatch.setattr(pp, '_bounded_shard_rows', eager)
    reference = tmp_path / 'reference'
    pp.extract(reference, [str(store_dir)], lo=0.0, hi=1.01, thin=1.0,
               max_rows=400, workers=2, chunk_rows=64)
    ref = json.loads((reference / 'manifest.json').read_text())
    assert man == ref
    for chunk in man['chunks']:
        assert (out / chunk['file']).read_bytes() == (reference / chunk['file']).read_bytes()


@pytest.mark.parametrize('fail', [False, True])
def test_bounded_shards_preserve_order_and_cancel_unconsumed_tasks(fail):
    from concurrent.futures import Future
    class Pool:
        def __init__(self):
            self.calls = []
        def submit(self, fn, batch):
            f = Future()
            self.calls.append((batch, f))
            # Only the first task finishes; later tasks stay pending to prove
            # close/error cancellation without timing-sensitive real threads.
            if len(self.calls) == 1:
                if fail:
                    f.set_exception(ValueError('bad shard'))
                else:
                    f.set_result(list(batch))
            return f
    pool = Pool()
    rows = pp._bounded_shard_rows(pool, iter(range(1000)), 2)
    if fail:
        with pytest.raises(ValueError, match='bad shard'):
            next(rows)
    else:
        assert [next(rows) for _ in range(4)] == [0, 1, 2, 3]
        rows.close()
    assert [batch for batch, _ in pool.calls] == [list(range(i, i+4)) for i in range(0, 16, 4)]
    assert all(f.cancelled() for _, f in pool.calls[1:])


def test_bounded_shards_refill_in_order_and_handle_empty_input():
    from concurrent.futures import Future
    class Pool:
        def submit(self, fn, batch):
            f = Future()
            f.set_result(list(batch))
            return f
    assert list(pp._bounded_shard_rows(Pool(), [], 2)) == []
    assert list(pp._bounded_shard_rows(Pool(), range(101), 2)) == list(range(101))


def _compose_part(root, *, tagged=True):
    root.mkdir()
    part = _chunk_dir(root, ROWS, with_tags=tagged)
    manifest = json.loads((part / 'manifest.json').read_text())
    if tagged:
        manifest['explore_flag_names'] = {str(k): v for k, v in pp.EXPLORE_FLAG_NAMES.items()}
    (part / 'manifest.json').write_text(json.dumps(manifest))
    return part


def test_composer_cli_preserves_tags_and_bytes(tmp_path, capsys):
    from scripts.compose_policy_rows import main
    first, second = _compose_part(tmp_path / 'first'), _compose_part(tmp_path / 'second')
    originals = [(p / 'chunk-00000.npz').read_bytes() for p in (first, second)]
    out = tmp_path / 'joined'
    main([str(out), '--part', 'first', str(first), '--part', 'second', str(second)])
    assert json.loads(capsys.readouterr().out)['explore_flag_counts'] == {'0': 2, '1': 2, '2': 4}
    for tag, path, original in zip(('first', 'second'), (first, second), originals):
        link = out / f'{tag}-chunk-00000.npz'
        assert link.is_symlink() and link.resolve() == path / 'chunk-00000.npz'
        assert link.read_bytes() == original


@pytest.mark.parametrize('bad', ['untagged', 'encoder', 'counts', 'missing_array', 'scale', 'escape'])
def test_composer_refuses_bad_parts_before_creating_output(tmp_path, bad):
    from scripts.compose_policy_rows import compose
    first = _compose_part(tmp_path / 'first')
    second = _compose_part(tmp_path / 'second', tagged=bad != 'untagged')
    path = second / 'manifest.json'
    manifest = json.loads(path.read_text())
    if bad == 'encoder':
        manifest['enc_version'] = 4
    elif bad == 'counts':
        manifest['explore_flag_counts']['2'] += 1
    elif bad == 'missing_array':
        chunk = second / 'chunk-00000.npz'
        with np.load(chunk) as arrays:
            kept = {k: arrays[k] for k in arrays.files if k != 'explore_margin'}
        np.savez_compressed(chunk, **kept)
    elif bad == 'scale':
        manifest['values_scale'] = 'levels'
    elif bad == 'escape':
        manifest['chunks'][0]['file'] = '../chunk-00000.npz'
    path.write_text(json.dumps(manifest))
    out = tmp_path / 'refused'
    with pytest.raises(ValueError):
        compose(out, [('first', first), ('second', second)])
    assert not out.exists()


def test_composer_refuses_duplicate_inputs_and_existing_output(tmp_path):
    from scripts.compose_policy_rows import compose
    part = _compose_part(tmp_path / 'part')
    out = tmp_path / 'out'
    for parts in ([], [('same', part), ('same', part)],
                  [('a', part), ('b', part)], [('../bad', part)]):
        with pytest.raises(ValueError):
            compose(out, parts)
        assert not out.exists()
    second = _compose_part(tmp_path / 'second')
    (second / 'chunk-00000.npz').rename(second / 'b-chunk-00000.npz')
    manifest = json.loads((second / 'manifest.json').read_text())
    manifest['chunks'][0]['file'] = 'b-chunk-00000.npz'
    (second / 'manifest.json').write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match='names collide'):
        compose(out, [('a-b', part), ('a', second)])
    assert not out.exists()
    out.mkdir()
    (out / 'sentinel').write_text('preserve')
    with pytest.raises(ValueError, match='already exists'):
        compose(out, [('a', part)])
    assert (out / 'sentinel').read_text() == 'preserve'

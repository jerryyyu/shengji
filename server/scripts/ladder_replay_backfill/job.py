"""The ladder's own replay job over deals.jsonl.gz, with the served House R56. No rests; run it with nice, from the folder that holds models/.

  job.py PART PARTS      writes job-PART.jsonl, newest game first, because the server works from the other end. Goes on where it stopped.
  job.py check COUNT     plays COUNT random finished rounds again; each must come out the same. This ties results to today's inputs.
  job.py same            plays rounds of a made-up game through the server's own set-up and through this one, which must agree.
"""
import asyncio, json, os, random, sys, time
from pathlib import Path
from inputs import fingerprints, need, publish, read_deals
B = Path(__file__).resolve().parent; SPEC = B.parent / 'r56.json'
SECRET = b'trial'   # of the replays' own random choices


def main():
    spec = json.loads(SPEC.read_text()); os.environ.update(spec['env'], SHENGJI_BOT=spec['policy'])
    from shengji.engine.cards import RANKS
    from shengji.engine.game import Game
    from shengji.ladder import replays
    from shengji.ladder.model_worker import ModelWorker
    from shengji.ladder.store import GameRow, RoundRow
    need(Path(replays.__file__).is_relative_to(B / 'tree'), 'the code is not from tree/, set PYTHONPATH')
    now = fingerprints(B, SPEC, Path.cwd(), __file__)
    server_set_up = replays.game_before

    def set_up(d):
        g = Game(random.Random(0)); g.level_idx = [RANKS.index(x) for x in d['levels']]; g.banker = d['banker']; g.round_no = d['round'] - 1
        start = g.start_round
        def go():
            r = start(); r.deck = list(d['deck']); r.kitty = r.deck[100:]
            need(r.trump_rank == d['trump_rank'], 'another trump rank', d['game'], d['round']); return r
        g.start_round = go; return g

    class Clock:
        now = staticmethod(time.monotonic)
        @staticmethod
        async def sleep(_s): await asyncio.sleep(0)
    class Rt: store = None; clock = Clock

    async def play(r, d):
        replays.game_before = lambda *_: set_up(d)
        x = await r.play(type('R', (), {'id': d['game'], 'seed_secret': SECRET})(), [], number=d['round'])
        return {'round': f"{d['game']}-{d['round']}", 'banker': x.banker, 'winner_team': x.winner_team, 'level_change': x.level_change}

    async def run(r):
        part, parts = int(sys.argv[1]), int(sys.argv[2]); out, meta = B / f'job-{part}.jsonl', B / f'job-{part}.inputs.json'
        if meta.exists(): need(json.loads(meta.read_text()) == now, meta.name, 'names other inputs')
        else: need(not out.exists(), out.name, 'has no fingerprints'); publish(meta, now)
        done = {json.loads(l)['round'] for l in out.open()} if out.exists() else set()
        with out.open('a') as f:
            for d in read_deals(B / 'deals.jsonl.gz')[::-1][part::parts]:
                if f"{d['game']}-{d['round']}" in done: continue
                t = time.time(); row = await play(r, d)
                f.write(json.dumps({**row, 'seconds': round(time.time() - t, 2)}) + '\n'); f.flush()

    async def check(r):
        deals = {f"{d['game']}-{d['round']}": d for d in read_deals(B / 'deals.jsonl.gz')}
        rows = [json.loads(l) for p in sorted(B.glob('job-*.jsonl')) for l in p.open()]
        for row in random.sample(rows, int(sys.argv[2])):
            row.pop('seconds'); again = await play(r, deals[row['round']]); need(again == row, 'came out differently:', row, again)
        print('the same again:', sys.argv[2], 'of', len(rows))

    async def same(r):
        config = {'start_level': '2', 'games_to_win': 1}
        row = GameRow('g_madeup', 'finished', SECRET, config, ['a', 'b', 'c', 'd'], '', 0, 1, None, True)   # noqa
        rounds, n = [], 0
        for number in range(1, 7):
            game = server_set_up(row, rounds, number); rnd = game.start_round()
            d = {'game': row.id, 'round': number, 'levels': list(game.levels), 'banker': game.banker, 'deck': list(rnd.deck), 'trump_rank': rnd.trump_rank}
            replays.game_before = server_set_up; x = await r.play(row, rounds, number=number)
            theirs = {'round': f'{row.id}-{number}', 'banker': x.banker, 'winner_team': x.winner_team, 'level_change': x.level_change}
            ours = await play(r, d); need(ours == theirs, 'the two set-ups differ:', theirs, ours); n += 1
            rounds.append(RoundRow(row.id, number, x.banker, True, 'S', 0, 0, x.winner_team, x.level_change))
        print('both set-ups agree on', n, 'rounds; levels reached', game.levels)

    async def go():
        w = ModelWorker(timeout_s=300)
        try: await {'check': check, 'same': same}.get(sys.argv[1], run)(replays.Replayer(Rt, w))
        finally: await w.close()
    asyncio.run(go())


if __name__ == '__main__': main()

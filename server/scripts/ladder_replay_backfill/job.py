"""The ladder's own replay job over deals.jsonl.gz, with the served House R56: job.py PART PARTS (writes job-PART.jsonl). Newest game id first, because the server works from the other end. No rests; run it with nice."""
import asyncio, gzip, json, os, random, sys, time
from pathlib import Path
T = Path(__file__).resolve().parent.parent; B = Path(__file__).resolve().parent
def main():
    spec = json.loads((T / 'r56.json').read_text()); os.environ.update(spec['env'], SHENGJI_BOT=spec['policy'])
    from shengji.engine.cards import RANKS
    from shengji.engine.game import Game
    from shengji.ladder import replays
    from shengji.ladder.model_worker import ModelWorker
    part, parts = int(sys.argv[1]), int(sys.argv[2]); out = B / f'job-{part}.jsonl'
    done = {json.loads(l)['round'] for l in out.open()} if out.exists() else set()
    deals = [json.loads(l) for l in gzip.open(B / 'deals.jsonl.gz', 'rt')][::-1][part::parts]
    first = {}
    def before(row, rounds, number):
        d = first['d']; g = Game(random.Random(0)); g.level_idx = [RANKS.index(x) for x in d['levels']]; g.banker = d['banker']; g.round_no = number - 1
        start = g.start_round
        def go():
            r = start(); r.deck = list(d['deck']); r.kitty = r.deck[100:]; assert r.trump_rank == d['trump_rank']; return r
        g.start_round = go; return g
    replays.game_before = before
    class Clock:
        now = staticmethod(time.monotonic)
        @staticmethod
        async def sleep(_s): await asyncio.sleep(0)
    class Rt: store = None; clock = Clock
    async def go():
        w = ModelWorker(timeout_s=300); r = replays.Replayer(Rt, w)
        with out.open('a') as f:
            for d in deals:
                gid, no = d['game'], d['round']; n = f'{gid}-{no}'; first['d'] = d
                if n in done: continue
                t = time.time(); x = await r.play(type('R', (), {'id': gid, 'seed_secret': b'trial'})(), [], number=int(no))
                f.write(json.dumps({'round': n, 'banker': x.banker, 'winner_team': x.winner_team, 'level_change': x.level_change, 'seconds': round(time.time() - t, 2)}) + '\n'); f.flush()
        await w.close()
    asyncio.run(go())
if __name__ == '__main__': main()

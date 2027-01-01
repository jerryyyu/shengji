# Sheng Ji (升级 / Tractor)

A Chinese partnership card game for four, with a bot that learned to play from its own games.

**Play:** [playshengji.com](https://playshengji.com) in a browser, or the [iPhone and iPad app](https://apps.apple.com/app/id6833598710).
Play the bots, share a code with friends, or find a game online.

**New to the game?** Start with the [rules](https://playshengji.com/rules).

**Built your own bot?** Enter it in the [bot ladder](https://playshengji.com/ladder). The starter kit is
[open-shengji](https://github.com/jerryyyu/open-shengji).

**Curious how the bot was made?** Read the [tech report](https://playshengji.com/report).

## How the bot plays

<img src="docs/visuals/decision-steps.svg" alt="One bot decision in four steps: guess the hidden hands, pick candidate plays, try each play in every guessed deal, and choose the best on average.">

1. **Guess the hidden hands.** A transformer reads every card played so far and draws 64 possible deals.
2. **Pick candidates.** The same network suggests 8 plays worth trying.
3. **Try each one** in all 64 deals, and score how the round is likely to end.
4. **Play the best on average.** With 7 or fewer cards left in each hand, it solves the ending exactly instead.

It sees only its own cards and the public play, and it runs on one CPU core. More detail: the
[tech report](https://playshengji.com/report) and [docs/BOT.md](docs/BOT.md).

## Run it locally

You need Node.js and [uv](https://docs.astral.sh/uv/).

```bash
cd web && npm install && npm run build && cd ..
cd server && uv sync && uv run shengji-server
```

Open http://localhost:8000, create a room and add three bots. For frontend work, run `npm run dev` in `web/`.

## Tests

```bash
(cd server && uv run python scripts/test_checkout.py --engine pure -- -q)
(cd web && npm run lint && npm test)
```

## Where things are

| path | what it holds |
|---|---|
| `server/shengji/engine/` | the rules |
| `server/shengji/ai/`, `train/`, `rl/` | the bots, the search and the training code |
| `server/shengji/api/` | the game server |
| `web/` | the website, and the iPhone app that wraps it |
| [docs/BOT.md](docs/BOT.md) | the bot, its measured results, the full code layout and the tools |
| [PROTOCOL.md](PROTOCOL.md) | the WebSocket messages |
| [DEPLOY.md](DEPLOY.md) | releases and rollback |
| [RL_PLAN.md](RL_PLAN.md), [AI_POLICIES.md](AI_POLICIES.md) | the research plan and what each change measured |
| [AGENTS.md](AGENTS.md) | how the coding agents work here |

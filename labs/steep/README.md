# Steep

A single-player Shengji table in a tea shop at night: static files, no build step, three.js vendored in `lib/`.

- Run: `python3 -m http.server` in this folder, then open the printed port.
- `js/rules.js` follows the server engine. `test/gen_reference.py <repo>/server 400` records rounds from the Python
  engine and `node test/rules.mjs <file>` replays them, comparing legality, failed throws, winners and points.
- `js/ai.js` holds the opponents; `node test/bots.mjs` plays them against each other.
- `assets/` is generated: `tools/sculpt.py` (tea pets and teapot), `tools/textures.py`, `tools/room.py` (room model and
  light bake, needs `bpy`), `tools/lane.py` + `tools/lane_pack.py` (the view outside), `tools/pack.py` (packs it all).
- Wood and cloth start from CC0 textures (ambientCG Wood 049, ShareTextures Fabric 067).

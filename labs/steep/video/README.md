# How-to-play video

A vertical 1080×1920 film staged on the Steep table, drawn frame by frame, so render speed does not affect playback.

1. `script.json` is the narration. `python tts.py af_heart 1.15 a` speaks it and writes word timings to `a.json`.
   It needs the Kokoro-82M ONNX model with its duration output exposed as `kk/ts.onnx`, and `kk/voices.bin`.
2. `film.js` is the direction: every card, camera move and label is tied to a spoken word. `film.css` styles the labels.
3. `node shoot.js still out .8 trump:.5,app:1` draws single frames at a point in a line, for checking.
4. `node shoot.js log`, `node mix.js`, `python mix.py` make `mix.wav`.
5. `node shoot.js part final 2 K 4` for K = 0 to 3 draws all frames; ffmpeg joins them with the sound.

The app footage at the end comes from `capture_app.mjs`, run from `web/e2e/` against a local server; `cast.json` lists the frames.

"""Value-net forward cost per row vs batch size, on the served package (float64 NumPy, one BLAS thread).

Rows are zeros with valid one-hots (cost does not depend on values for dense GEMMs).
"""
import json
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "server"))
from shengji.ai.cwv_numpy import PERSPECTIVE_DIM, WORLD_RECEIVERS, N_CARDS, load_numpy_checkpoint  # noqa

m = load_numpy_checkpoint(str(Path.home() / "Projects/shengji-wt/pkg/smv3out-491ee4bf.npz"))
cfg = m.config
out = {"architecture": cfg.architecture, "trunk_block": cfg.trunk_block, "width": cfg.width,
       "trunk_layers": cfg.trunk_layers, "public_dim": cfg.public_dim, "rows": {}}
for b in (1, 16, 64, 128, 256, 512, 1024, 2048):
    p = np.zeros((b, cfg.public_dim)); w = np.zeros((b, WORLD_RECEIVERS, N_CARDS))
    q = np.zeros((b, PERSPECTIVE_DIM)); q[:, 0] = 1
    m.probabilities(p, w, q)
    reps = max(3, int(4096 / b))
    t = time.perf_counter()
    for _ in range(reps):
        m.probabilities(p, w, q)
    us = 1e6 * (time.perf_counter() - t) / reps / b
    flat = np.zeros((b, cfg.public_dim + WORLD_RECEIVERS * N_CARDS + PERSPECTIVE_DIM), dtype=np.float32)
    flat[:, -PERSPECTIVE_DIM] = 1
    m.policy_log_odds(flat)
    t = time.perf_counter()
    for _ in range(reps):
        m.policy_log_odds(flat)
    pus = 1e6 * (time.perf_counter() - t) / reps / b
    out["rows"][b] = {"value_us_per_row": us, "policy_us_per_row": pus}
    print(b, round(us, 2), round(pus, 2), flush=True)
(Path(__file__).parent / "out" / "bench_value_net.json").write_text(json.dumps(out, indent=1))
print(json.dumps({k: v for k, v in out.items() if k != "rows"}))

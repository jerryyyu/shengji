"""Score confidence-gated choices on already matched W64 and width ballots."""
from __future__ import annotations

import math

import numpy as np

from .distill_student import ballot_features

THRESHOLDS = (0.0, 0.0025, 0.005, 0.01, 0.02, 0.04, 0.08)


class HybridSweep:
    def __init__(self, trunk, head, *, student_fly_p99, width_fly_scale):
        if not all(math.isfinite(x) and x > 0 for x in (student_fly_p99, width_fly_scale)):
            raise ValueError("positive finite student timing and width calibration are required")
        self.trunk = trunk
        self.head = head
        self.student_fly_p99 = student_fly_p99
        self.width_fly_scale = width_fly_scale
        self.rows = []

    def observe(self, reference, width, width_result, *, seed, row_index):
        ballot = reference["candidates"]
        cards = [option["cards"] for option in ballot]
        w64_index = cards.index(reference["choice"])
        width_index = cards.index(width["choice"])
        margin, student_index = None, 0
        if len(ballot) > 1:
            scores = self.head.predict(ballot_features(self.trunk, reference["actor"], ballot))
            if scores.shape != (len(ballot), 2) or not np.isfinite(scores).all():
                raise ValueError("expected aligned finite student choice and value scores")
            best, second = sorted(map(float, scores[:, 1]), reverse=True)[:2]
            margin = best - second
            student_index = int(np.argmax(scores[:, 0]))
        values = reference["values"]
        self.rows.append(dict(
            seed=seed, row_index=row_index, phase="final" if reference["actor"]["final"] else "deal",
            candidates=len(ballot), margin=margin, student_index=student_index, width_index=width_index,
            w64_index=w64_index, student_regret=max(0.0, values[w64_index] - values[student_index]),
            width_regret=width_result[1], width_seconds=width["seconds"],
        ))

    def report(self):
        if not self.rows:
            raise ValueError("hybrid sweep has no matched admissions")
        margin = np.array([math.inf if row["margin"] is None else row["margin"] for row in self.rows])
        student_ok = [row["student_index"] == row["w64_index"] for row in self.rows]
        width_ok = [row["width_index"] == row["w64_index"] for row in self.rows]
        student_regret = [row["student_regret"] for row in self.rows]
        width_regret = [row["width_regret"] for row in self.rows]
        # This is a latency projection using one calibrated width cost per matched call.
        width_fly_seconds = np.array([row["width_seconds"] for row in self.rows]) * self.width_fly_scale
        selectable = margin[np.isfinite(margin)]
        thresholds = set(THRESHOLDS)
        if selectable.size:
            thresholds.add(math.nextafter(float(selectable.max()), math.inf))
        frontier = []
        for threshold in sorted(thresholds):
            escalate = margin < threshold
            projected = self.student_fly_p99 + np.where(escalate, width_fly_seconds, 0)
            frontier.append(dict(
                threshold=threshold,
                escalated=int(escalate.sum()),
                escalation_share=float(escalate.mean()),
                agreement=float(np.where(escalate, width_ok, student_ok).mean()),
                mean_positive_w64_regret=float(np.where(escalate, width_regret, student_regret).mean()),
                projected_fly_p99_seconds=float(np.sort(projected)[math.ceil(0.99 * len(projected)) - 1]),
            ))
        return dict(admitted=len(self.rows), student_fly_p99_seconds=self.student_fly_p99,
                    width_fly_scale=self.width_fly_scale, diagnostic_only=True, frontier=frontier)

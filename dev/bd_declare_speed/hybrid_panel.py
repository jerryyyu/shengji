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

    def observe(self, reference, width, width_result):
        ballot = reference["candidates"]
        scores = self.head.predict(ballot_features(self.trunk, reference["actor"], ballot))
        if scores.shape != (len(ballot), 2) or not np.isfinite(scores).all() or len(ballot) < 2:
            raise ValueError("expected aligned finite student choice and value scores")
        best, second = sorted(map(float, scores[:, 1]), reverse=True)[:2]
        cards = [option["cards"] for option in ballot]
        index = int(np.argmax(scores[:, 0]))
        w64_index = cards.index(reference["choice"])
        regret = max(0.0, reference["values"][w64_index] - reference["values"][index])
        self.rows.append((best - second, index == w64_index, regret, *width_result, width["seconds"]))

    def report(self):
        if not self.rows:
            raise ValueError("hybrid sweep has no matched admissions")
        margin, student_ok, student_regret, width_ok, width_regret, width_seconds = np.array(self.rows).T
        # This is a latency projection using one calibrated width cost per matched call.
        width_fly_seconds = width_seconds * self.width_fly_scale
        thresholds = sorted(set((*THRESHOLDS, math.nextafter(float(margin.max()), math.inf))))
        frontier = []
        for threshold in thresholds:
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

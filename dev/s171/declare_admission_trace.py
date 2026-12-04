"""Correlate room declare workers and commits across overlapping deal tasks."""

from contextvars import ContextVar
from hashlib import sha256
import json
from time import perf_counter


class DeclareAdmissionTrace:
    def __init__(self, receipt_for):
        self.receipt_for = receipt_for
        self.current = ContextVar("declare_admission", default=None)
        self.attempts = []

    def _attempt(self, seat):
        attempt = self.current.get()
        if attempt is None or attempt["seat"] != seat:
            raise ValueError("declare event did not match its task's admission")
        return attempt

    def event(self, seat, name, elapsed):
        if name == "queued":
            attempt = dict(seat=seat, status=name, queued_at=perf_counter())
            self.attempts.append(attempt)
            self.current.set(attempt)
            return
        if name == "heartbeat":
            return
        attempt = self._attempt(seat)
        previous = attempt["status"]
        allowed = {"queued": {"running", "cancelled"}, "running": {"completed", "cancelled", "error"}}
        if name not in allowed.get(previous, ()):
            raise ValueError("unexpected declare admission event order")
        if name == "running":
            attempt["queue_seconds"] = elapsed
        elif name == "completed":
            attempt["completed_at"] = perf_counter()
        attempt.update(status=name, elapsed_seconds=elapsed)

    def evaluated(self, seat, record, *, final, hand_cards, round_snapshot=None, choice=None):
        attempt = self.current.get()
        if attempt is not None and attempt["status"] == "running":
            attempt = self._attempt(seat)
            if "receipt" in attempt:
                raise ValueError("declare admission measured more than one evaluation")
            attempt.update(final=final, snapshot_hand_cards=hand_cards,
                           receipt=self.receipt_for("declare", record))
            if round_snapshot is not None:
                declaration = round_snapshot.declaration
                attempt["_decision_input"] = (
                    tuple(round_snapshot.hands[seat]), tuple(map(len, round_snapshot.hands)),
                    round_snapshot.banker, round_snapshot.trump_rank, round_snapshot.first_round, round_snapshot.phase,
                    None if declaration is None else (declaration["seat"], tuple(declaration["cards"])),
                )
                attempt["choice"] = sorted(choice or ())
            if isinstance(record, dict):
                attempt["worlds"] = record.get("worlds")
                attempt["worlds_completed"] = record.get("worlds_completed")
                attempt["evaluated"] = record.get("evaluated")
                attempt["world_pool_reused"] = record.get("world_pool_reused", False)

    def committed(self, seat, record, *, hand_cards):
        attempt = self._attempt(seat)
        if attempt["status"] != "completed" or attempt.get("receipt") != self.receipt_for("declare", record):
            raise ValueError("committed declaration differs from the measured search")
        if "commit_seconds" in attempt:
            raise ValueError("declare admission committed twice")
        attempt["commit_seconds"] = perf_counter() - attempt["queued_at"]
        attempt["commit_hand_cards"] = hand_cards

    def finish(self, first_card_at):
        if any(a["status"] in ("queued", "running") for a in self.attempts):
            raise ValueError("declare admission still live at the end of the deal")
        if any(a["status"] == "completed" and "receipt" not in a for a in self.attempts):
            raise ValueError("completed declare admission has no outcome receipt")
        rows = []
        for attempt in self.attempts:
            row = {key: value for key, value in attempt.items() if key not in ("queued_at", "completed_at")}
            if "_decision_input" in row:
                material = json.dumps(row.pop("_decision_input"), separators=(",", ":")).encode()
                row["decision_snapshot_sha256"] = sha256(material).hexdigest()
            if "completed_at" in attempt:
                row["completed_after_first_card"] = attempt["completed_at"] - first_card_at
            rows.append(row)
        return rows

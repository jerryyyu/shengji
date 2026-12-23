"""Replay room requests in a fresh host interpreter with the app's own modules."""

import importlib
import json
import sys
from pathlib import Path


def worked(bot: object, kind: str) -> bool:
    """Witness actual value or search work, even when fallback cards agree."""
    if kind == "bury":
        rec = getattr(getattr(bot, "served", bot), "last_bury_record", None) or {}
        site = rec.get("unified_value") or {}
        return site.get("rows", 0) > 0 and not site.get("error")
    if kind != "play":
        return False
    rec = getattr(bot, "last_decision_record", None) or {}
    if rec.get("mode") == "search_free":
        return rec.get("schema") == "relaxed-decision-v1" and rec.get("candidates", 0) > 1 and "top_margin" in rec
    return (rec.get("schema") == "pv-search-decision-v1" and rec.get("work_complete") is True
            and rec.get("worlds", 0) > 0)


def main() -> None:
    app, output, requests = map(Path, sys.argv[1:])
    sys.path.insert(0, str(app))
    offline_bot = importlib.import_module("offline_bot")

    identity = json.loads(offline_bot.init(str(app), str(output), 13))
    choices = []
    for i, request in enumerate(json.loads(requests.read_text())):
        token = str(i)
        decision = json.loads(offline_bot.decide(json.dumps({**request, "token": token})))
        if not json.loads(offline_bot.settle(token, accepted=True))["adopted"]:
            raise RuntimeError(f"decision {token} was not committed")
        decision["worked"] = worked(offline_bot._SESSIONS[request["level"]]["bot"], request["kind"])
        choices.append(decision)

    # A host editable install must never supply a missing part of the app.
    for name, module in sys.modules.items():
        if name in {"offline_bot", "belief_bundle", "shengji"} or name.startswith("shengji."):
            path = getattr(module, "__file__", None)
            if path and not Path(path).resolve().is_relative_to(app):
                raise RuntimeError(f"{name} loaded outside the payload from {path}")
    (output / "replay.json").write_text(json.dumps([identity, choices]))


if __name__ == "__main__":
    main()

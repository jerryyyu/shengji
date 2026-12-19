"""The generated blocks of the public ``SPEC.md``, read from the server code.

``SPEC.md`` marks each block ``<!-- BEGIN generated:NAME -->`` ...
``<!-- END generated:NAME -->``; ``render_spec`` replaces what lies between
with what the server says now: the route table (with each route's
authentication, read from its handler), every error code the API and the
table can answer, the rate limits, the match and API constants, every
message the engine refuses a move with, an example ``/info`` answer and a
real seat view from the golden games. A marker with no generator, or a
generator with no marker, refuses.
"""
from __future__ import annotations

import ast
import asyncio
import inspect
import json
import re
from collections.abc import Callable, Mapping
from dataclasses import asdict, fields
from types import ModuleType, SimpleNamespace
from typing import Any, TypeGuard

from fastapi.routing import APIRoute

from shengji.engine import legal as engine_legal
from shengji.engine import round as engine_round
from shengji.ladder import actions, config, keys, matchmaker, ratings, routes, table
from shengji.ladder import view as ladder_view
from shengji.ladder.matchmaker import engine_digest, table_config

BLOCK = re.compile(r"(<!-- BEGIN generated:(?P<name>[a-z_]+) -->\n).*?(<!-- END generated:(?P=name) -->)", re.S)
# how each rate-limit bucket is keyed, by the expression the routes pass
KEYED = {"bot.id": "per bot", "client_ip(request)": "per client address", "tag": "per network (IPv4 /24, IPv6 /48)",
         "ip": "per client address"}
CONSTANTS: dict[str, tuple[Callable[[], object], str]] = {
    "spec": (lambda: ladder_view.SPEC_VERSION, "Spec version, in every view and in `/info`."),
    "action_deadline_s": (lambda: table.TableConfig().action_deadline_s, "Seconds a seat has for each decision."),
    "deal_card_s": (lambda: config.LadderSettings().deal_card_s, "Seconds between dealt cards (the slow live deal)."),
    "strikes_in_row": (lambda: table.TableConfig().strikes_in_row, "Strikes in a row that forfeit the seat."),
    "strikes_per_match": (lambda: table.TableConfig().strikes_per_match, "Strikes in one match that forfeit the seat."),
    "illegal_per_decision": (lambda: table.TableConfig().illegal_per_decision,
                             "Illegal attempts on one decision before it is autoplayed with a strike."),
    "games_to_win": (lambda: table.TableConfig().games_to_win, "Games a team must win: a match is one full game to A."),
    "start_level": (lambda: table.TableConfig().start_level, "Both teams' starting level."),
    "round_pause_s": (lambda: table.TableConfig().round_pause_s, "Pause between rounds."),
    "long_poll_max_s": (lambda: config.LadderSettings().long_poll_max_s, "Longest `wait` a view request may ask for."),
    "seen_window_s": (lambda: config.LadderSettings().seen_window_s,
                      "A queued bot is seated only if it sent a request this recently."),
    "body_max": (lambda: routes.BODY_MAX, "Largest request body, in bytes."),
    "legal_cap": (lambda: actions.LEGAL_CAP, "Most actions listed in `decision.legal.actions`."),
    "name_pattern": (lambda: routes.NAME_RE.pattern, "Bot names (after trimming spaces)."),
    "reserved_names": (lambda: ", ".join(sorted(routes.RESERVED_NAMES)),
                       "Names refused, as are names starting with `house`."),
    "description_max": (lambda: routes.DESCRIPTION_MAX, "Longest bot description."),
    "registrations_per_day": (lambda: routes.REGISTRATIONS_PER_DAY, "Bots one network may register per day."),
    "placement_rounds": (lambda: ratings.PROVISIONAL_ROUNDS, "Rated rounds needed for placement."),
    "placement_partners": (lambda: ratings.PROVISIONAL_PARTNERS, "Distinct partners needed for placement."),
    "network_slots": (lambda: matchmaker.NETWORK_SLOTS, "Live queued bots allowed per network."),
    "key_prefix": (lambda: keys.KEY_PREFIX, "Every API key starts with this."),
}


def _public_tree(module: ModuleType) -> ast.Module:
    """Exclude operator handlers from the same blocks that describe bot requests."""
    tree = ast.parse(inspect.getsource(module))
    if module is routes:
        private = {r.endpoint.__name__ for r in routes.router.routes
                   if isinstance(r, APIRoute) and _auth(r.endpoint) is None}
        tree.body = [node for node in tree.body
                     if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) or node.name not in private]
    return tree


def _calls(module: ModuleType, func: str) -> list[ast.Call]:
    tree = _public_tree(module)
    return [n for n in ast.walk(tree)
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == func]


def _text(node: ast.expr, module: ModuleType) -> str:
    """A message argument as text: a constant as it is, an f-string with
    module constants filled in and anything else in it shown as ``…``; any
    other expression (a message passed through) as the empty string."""
    if isinstance(node, ast.Constant):
        return str(node.value)
    if not isinstance(node, ast.JoinedStr):
        return ""
    return "".join(str(v.value) if isinstance(v, ast.Constant) else _filled(v, module) for v in node.values)


def _filled(value: ast.expr, module: ModuleType) -> str:
    if not isinstance(value, ast.FormattedValue):
        return "…"
    try:
        return str(eval(compile(ast.Expression(value.value), "<spec>", "eval"), vars(module)))
    except NameError:
        return "…"


def _reason(call: ast.Call) -> str | None:
    """The constant ``reason`` an ``extra={...}`` argument carries, if any."""
    pairs = [(k, v) for kw in call.keywords if kw.arg == "extra" and isinstance(kw.value, ast.Dict)
             for k, v in zip(kw.value.keys, kw.value.values, strict=True)]
    return next((str(v.value) for k, v in pairs
                 if isinstance(k, ast.Constant) and k.value == "reason" and isinstance(v, ast.Constant)), None)


ErrorRows = dict[tuple[int, str], dict[str, list[str]]]


def _add(rows: ErrorRows, status: int, code: str, *, message: str, reason: str | None) -> None:
    row = rows.setdefault((status, code), {"messages": [], "reasons": []})
    if message and message not in row["messages"]:
        row["messages"].append(message)
    if reason and reason not in row["reasons"]:
        row["reasons"].append(reason)


def errors() -> ErrorRows:
    """Every (HTTP status, code) the API answers, with its messages."""
    rows: ErrorRows = {}
    for call in _calls(routes, "ApiError"):
        status, code = (call.args[0], call.args[1])
        if not (isinstance(status, ast.Constant) and isinstance(status.value, int) and isinstance(code, ast.Constant)):
            continue  # the table-error translation, rendered below
        _add(rows, status.value, str(code.value), message=_text(call.args[2], routes), reason=_reason(call))
    for call in _calls(table, "LadderError"):
        code = call.args[0].value if isinstance(call.args[0], ast.Constant) else None
        status = next(k.value.value for k in call.keywords
                      if k.arg == "status" and isinstance(k.value, ast.Constant) and isinstance(k.value.value, int))
        extra = {"reason": _reason(call)} if _reason(call) else {}
        exc = table.LadderError(str(code), _text(call.args[1], table), status=int(status), extra=extra)
        api = routes._table_error(SimpleNamespace(rev=0), exc)  # pyright: ignore[reportArgumentType]
        _add(rows, api.status, api.code, message=api.message, reason=api.extra.get("reason"))  # pyright: ignore[reportArgumentType]
    for message in _failed_auth_messages():
        _add(rows, 401, "unauthorized", message=message, reason=None)
    _add(rows, 422, "illegal_action", message="the engine's message (listed below)", reason=None)
    for call in _calls(actions, "BadAction"):
        _add(rows, 400, "bad_action", message=_text(call.args[0], actions), reason=None)
    return rows


def _md_cell(text: str) -> str:
    return text.replace("|", "\\|")


def _failed_auth_messages() -> list[str]:
    """The messages bots can get from ``_failed_auth`` (the admin one aside)."""
    calls = [n for n in ast.walk(_public_tree(routes))
             if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "_failed_auth"]
    texts = [_text(c.args[1], routes) for c in calls]
    return [t for t in texts if t and "admin" not in t]


def render_errors() -> str:
    lines = ["| HTTP | `code` | messages | `reason` |", "|---|---|---|---|"]
    for (status, code), row in sorted(errors().items()):
        reasons = ", ".join(f"`{r}`" for r in row["reasons"])
        lines.append(f"| {status} | `{code}` | {_md_cell(', '.join(f'`{m}`' for m in row['messages']))} | {reasons} |")
    return "\n".join(lines)


def _auth(handler: Callable[..., object]) -> str | None:
    source = inspect.getsource(handler)
    if "ladder.admin(" in source:
        return None
    return "key" if "ladder.bot(request)" in source else "none"


def render_routes() -> str:
    lines = ["| method | path | auth |", "|---|---|---|"]
    for route in routes.router.routes:
        auth = _auth(route.endpoint)  # pyright: ignore[reportAttributeAccessIssue]
        if auth is None:
            continue
        method = ",".join(sorted(route.methods))  # pyright: ignore[reportAttributeAccessIssue]
        lines.append(f"| `{method}` | `{route.path}` | {auth} |")  # pyright: ignore[reportAttributeAccessIssue]
    return "\n".join(lines)


def _is_limit_call(node: ast.AST) -> TypeGuard[ast.Call]:
    """``ladder.limit(ladder.limits.<bucket>, <key>)``."""
    if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "limit"):
        return False
    return len(node.args) == 2 and isinstance(node.args[0], ast.Attribute)


def render_limits() -> str:
    """Each bucket's limit and how it is keyed, read from the ``limit``
    calls in the routes (failed authentication counts per address)."""
    keyed: dict[str, set[str]] = {"auth_fail": {"ip"}}
    for node in ast.walk(_public_tree(routes)):
        if _is_limit_call(node):
            bucket = node.args[0]
            assert isinstance(bucket, ast.Attribute)
            keyed.setdefault(bucket.attr, set()).add(ast.unparse(node.args[1]))
    made = routes.Limits.make()
    lines = ["| bucket | requests | per seconds | counted |", "|---|---|---|---|"]
    for f in fields(made):
        limiter = getattr(made, f.name)
        how = ", ".join(sorted({KEYED[k] for k in keyed.get(f.name, ())})) or "-"
        lines.append(f"| `{f.name}` | {limiter.limit} | {limiter.window:g} | {how} |")
    return "\n".join(lines)


def render_constants() -> str:
    lines = ["| name | value | meaning |", "|---|---|---|"]
    lines += [f"| `{name}` | `{get()}` | {meaning} |" for name, (get, meaning) in CONSTANTS.items()]
    return "\n".join(lines)


def render_illegal() -> str:
    """Every message the engine refuses a declaration, burial or play with."""
    found: list[str] = []
    for module in (engine_legal, engine_round, table):
        for call in _calls(module, "IllegalPlay"):
            text = _text(call.args[0], module) if call.args else ""
            if text and text not in found:
                found.append(text)
    return "\n".join(f"- `{m}`" for m in found)


class _InfoLadder:
    """Just enough of a running ladder for the ``/info`` handler."""

    def __init__(self) -> None:
        settings = config.LadderSettings()
        self.settings = settings
        self.limits = SimpleNamespace(public=None)
        self.mm = SimpleNamespace(engine=engine_digest(), paused=False, house_policies=lambda: ["random"])

    def limit(self, *_: object) -> None:
        return None


def render_info() -> str:
    saved = routes.LADDER
    routes.LADDER = _InfoLadder()
    try:
        request = SimpleNamespace(headers={}, client=None)
        answer = asyncio.run(routes.info(request))  # pyright: ignore[reportArgumentType]
    finally:
        routes.LADDER = saved
    answer["engine_digest"] = "<16 hex>"
    assert answer["config"] == asdict(table_config(config.LadderSettings()))
    return "```json\n" + json.dumps(answer, indent=2) + "\n```"


WIDTH = 100


def compact_json(value: object, indent: str = "") -> str:
    """JSON with every value that fits on one line kept on one line."""
    flat = json.dumps(value)
    if len(indent) + len(flat) <= WIDTH or not isinstance(value, (dict, list)) or not value:
        return flat
    inner = indent + "  "
    if isinstance(value, list) and not any(isinstance(v, (dict, list)) for v in value):
        return "[\n" + _wrap([json.dumps(v) for v in value], inner) + f"\n{indent}]"
    if isinstance(value, dict):
        items = [f"{inner}{json.dumps(k)}: {compact_json(v, inner)}" for k, v in value.items()]
        return "{\n" + ",\n".join(items) + f"\n{indent}}}"
    items = [inner + compact_json(v, inner) for v in value]
    return "[\n" + ",\n".join(items) + f"\n{indent}]"


def _wrap(words: list[str], indent: str) -> str:
    lines = [indent]
    for word in words:
        if len(lines[-1]) + len(word) + 2 > WIDTH and lines[-1].strip():
            lines.append(indent)
        lines[-1] += word + ", "
    return "\n".join(line.rstrip(", ") if i == len(lines) - 1 else line.rstrip() for i, line in enumerate(lines))


def _view_block(views: Mapping[str, Any], label: str) -> str:
    """A golden-game view as a server would send it: the real engine digest,
    and a fresh decision's full deadline (a golden game runs no clock)."""
    view = json.loads(json.dumps(views[label]))
    view["engine"] = engine_digest()
    decision = view.get("decision")
    mid_deal = view["phase"] == "declare" and not view["round"]["deal"]["final"]
    if decision is not None and not mid_deal:
        decision["deadline_ms"] = int(table.TableConfig().action_deadline_s * 1000)
    legal = (decision or {}).get("legal") or {}
    if len(legal.get("actions", [])) > 6:
        legal["actions"] = [*legal["actions"][:6], "…"]
    return "```json\n" + compact_json(view) + "\n```"


def render_spec(text: str, *, views: Mapping[str, Any]) -> str:
    makers: dict[str, Callable[[], str]] = {
        "routes": render_routes, "errors": render_errors, "limits": render_limits, "constants": render_constants,
        "illegal": render_illegal, "info": render_info,
        "view_follow": lambda: _view_block(views, "play_follow"),
        "view_declare": lambda: _view_block(views, "declare_deal"),
        "view_bury": lambda: _view_block(views, "bury"),
    }
    seen: set[str] = set()

    def fill(m: re.Match[str]) -> str:
        name = m.group("name")
        if name not in makers:
            raise KeyError(f"SPEC.md marks a block no generator makes: {name}")
        seen.add(name)
        return f"{m.group(1)}{makers[name]()}\n{m.group(3)}"

    out = BLOCK.sub(fill, text)
    if seen != set(makers):
        raise KeyError(f"SPEC.md lacks blocks: {sorted(set(makers) - seen)}")
    return out


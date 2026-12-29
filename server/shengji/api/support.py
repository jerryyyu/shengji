"""The public support form and the public pages App Store Connect links to.

``POST /api/support`` appends one JSON line per message to
``support_messages.jsonl`` in ``accounts.data_dir()`` (the Fly volume in
production). Nothing is emailed and nothing stored is ever sent back: the
answer is ``{"ok": true}`` or an error code. A filled honeypot field reads as
success to its sender and is not stored.

``GET /support``, ``GET /privacy`` and ``GET /terms`` answer with the built page's
``index.html``, its canonical link and og:url naming that path, so a deep
link or a reload lands on the page; the web app picks the screen from the
path. ``GET /rules``, ``GET /rules/zh`` and ``GET /rules/zh-hant`` answer
with the static rules pages, which need no script, ``GET /report`` and
``/zh/report`` with the tech report, ``GET /bench`` and
``/bench-results`` with the RL Game Bench paper and its runs, and ``GET /guides``,
``/guides/<slug>``, ``/zh/guides``, ``/zh/guides/<slug>``, ``/zh-hant/guides``
and ``/zh-hant/guides/<slug>`` with the static guide pages built from
web/content/guides/. A retired guide's address (``MOVED_PAGES``) is a 301 to the page that
holds its content.

``GET /.well-known/apple-app-site-association`` (and the same file at the
root) tells iOS which links open the app instead of Safari: the invite link
``/?code=<code>`` and the older ``/?room=<code>``. Every other page, ``/``
alone included, stays in the browser. The Apple team ID comes from the
``APPLE_TEAM_ID`` environment variable; without a well-formed one the file
is a 404 and no link opens the app.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import threading
import time
import unicodedata
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel

from . import accounts

FILE_NAME = "support_messages.jsonl"
TOPICS = frozenset({"bug", "feedback", "account", "other"})
MESSAGE_MIN = 10
MESSAGE_MAX = 4000
EMAIL_MAX = 254
VERSION_MAX = 80
USER_AGENT_MAX = 400
# Five messages an hour per client address: enough for a person writing a
# follow-up, too few for a script to fill the volume.
RATE_LIMIT = 5
RATE_WINDOW = 3600.0
# A plausible address: one @, no spaces, a dot in the domain. Deliverability
# is not checkable without sending mail, which this server never does.
EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s.]+(\.[^@\s.]+)+$")
# Control characters other than the line breaks and tab a message may hold.
_MESSAGE_ALLOWED_CONTROLS = frozenset("\n\r\t")

LIMITER = accounts.RateLimiter(limit=RATE_LIMIT, window=RATE_WINDOW)
_write_lock = threading.Lock()

router = APIRouter()


class SupportPost(BaseModel):
    topic: Any = None
    message: Any = None
    email: Any = None
    # The honeypot: hidden from people, so only a form-filling script sets it.
    website: Any = None
    version: Any = None


def messages_path() -> Path:
    return accounts.data_dir() / FILE_NAME


def _clean_line(value: Any, limit: int) -> str | None:
    """A short single-line string with control characters dropped, or None."""
    if not isinstance(value, str):
        return None
    text = "".join(ch for ch in value if unicodedata.category(ch) != "Cc").strip()
    return text[:limit] or None


def validate(body: SupportPost) -> dict:
    """The fields to store, or ``HTTPException(400)`` with a short code."""
    topic = body.topic.strip().lower() if isinstance(body.topic, str) else ""
    if topic not in TOPICS:
        raise HTTPException(status_code=400, detail="bad_topic")
    if not isinstance(body.message, str):
        raise HTTPException(status_code=400, detail="message_too_short")
    message = "".join(ch for ch in body.message
                      if unicodedata.category(ch) != "Cc" or ch in _MESSAGE_ALLOWED_CONTROLS).strip()
    if len(message) < MESSAGE_MIN:
        raise HTTPException(status_code=400, detail="message_too_short")
    if len(message) > MESSAGE_MAX:
        raise HTTPException(status_code=400, detail="message_too_long")
    email: str | None = None
    if body.email is not None:
        if not isinstance(body.email, str):
            raise HTTPException(status_code=400, detail="bad_email")
        email = body.email.strip() or None
        if email is not None and (len(email) > EMAIL_MAX or not EMAIL_RE.match(email)):
            raise HTTPException(status_code=400, detail="bad_email")
    return {"topic": topic, "message": message, "email": email,
            "version": _clean_line(body.version, VERSION_MAX)}


def _append(record: dict) -> None:
    path = messages_path()
    line = (json.dumps(record, ensure_ascii=False) + "\n").encode("utf-8")
    with _write_lock:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "ab") as f:
            f.write(line)


async def _session_account(request: Request) -> dict | None:
    """The signed-in account behind the request, or None. A storage error
    reads as signed out: the message is still worth keeping."""
    token = request.cookies.get(accounts.COOKIE)
    if not token:
        return None
    try:
        return await accounts.STORE.run(accounts.STORE.session_user, token)
    except Exception:           # noqa: BLE001 - a message over an identity
        return None


@router.post("/api/support")
async def post_support(body: SupportPost, request: Request) -> dict:
    fields = validate(body)
    if not LIMITER.allow(accounts.client_ip(request)):
        raise HTTPException(status_code=429, detail="rate_limited")
    if isinstance(body.website, str) and body.website.strip():
        return {"ok": True}
    user = await _session_account(request)
    record = {
        "ts": round(time.time(), 3),
        "topic": fields["topic"],
        "message": fields["message"],
        "email": fields["email"],
        "account_id": int(user["id"]) if user else None,
        "account_name": accounts.effective_name(user) if user else None,
        "version": fields["version"],
        "user_agent": _clean_line(request.headers.get("user-agent"), USER_AGENT_MAX),
    }
    loop = asyncio.get_running_loop()
    try:
        await loop.run_in_executor(None, _append, record)
    except OSError as exc:
        raise HTTPException(status_code=503, detail="not_stored") from exc
    return {"ok": True}


# Static rules pages built from web/public/rules/: each URL answers with its
# own index.html, with or without the trailing slash, so the canonical
# address (no slash) is a 200 rather than the static mount's redirect.
# The canonical origin search engines, link previews and the iOS app are
# pointed at; shengji.fly.dev answers the same pages for older app builds.
SITE_ORIGIN = "https://playshengji.com"
# The info pages the web app draws from its path (web/src/support/route.ts).
INFO_PAGES = ("support", "privacy", "terms")
RULES_PAGES = {"/rules": "rules/index.html", "/rules/zh": "rules/zh/index.html",
               "/rules/zh-hant": "rules/zh-hant/index.html"}
# The tech report in English and Chinese, self-contained pages (web/scripts/import_report.ts).
REPORT_PAGES = {"/report": "report/index.html", "/zh/report": "zh/report/index.html"}
# The RL Game Bench paper and the browser for its runs, self-contained pages built in their own repository.
BENCH_PAGES = {"/bench": "bench/index.html", "/bench-results": "bench-results/index.html"}
# Pages whose content lives at another address: links and search results still
# name the old one.
MOVED_PAGES = {"/guides/cheat-sheet": "/rules", "/zh/guides/cheat-sheet": "/rules/zh",
               "/zh-hant/guides/cheat-sheet": "/rules/zh-hant"}
# The guides (web/scripts/build_guides.ts): a hub and one page per guide in each
# language, each its own index.html under these directories of the build.
GUIDE_DIRS = {"/guides": "guides", "/zh/guides": "zh/guides", "/zh-hant/guides": "zh-hant/guides"}
GUIDE_SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


def guide_pages(dist: Path) -> dict[str, str]:
    """Each guide page in the build, as ``{url path: file under dist}``. The
    slugs come from the build's directory names, read once at startup, so a
    request can only ever name a page that was built."""
    pages: dict[str, str] = {}
    for url, rel in GUIDE_DIRS.items():
        root = dist / rel
        if not (root / "index.html").is_file():
            continue
        pages[url] = f"{rel}/index.html"
        for child in sorted(root.iterdir()):
            if GUIDE_SLUG_RE.match(child.name) and (child / "index.html").is_file():
                pages[f"{url}/{child.name}"] = f"{rel}/{child.name}/index.html"
    return pages


# The iOS app's bundle identifier (appId in web/capacitor.config.ts).
APP_BUNDLE_ID = "com.jerryyu.shengji"
TEAM_ID_ENV = "APPLE_TEAM_ID"
TEAM_ID_RE = re.compile(r"^[A-Z0-9]{10}$")
AASA_PATHS = ("/.well-known/apple-app-site-association", "/apple-app-site-association")
# The links an invite uses (web/src/codes.ts codeLink, and the older ?room=).
# A component matches the path and the named query parameter; "?*" is one or
# more characters, so a bare "/" or an empty code stays in Safari.
INVITE_COMPONENTS = (
    {"/": "/", "?": {"code": "?*"}, "comment": "invite link"},
    {"/": "/", "?": {"room": "?*"}, "comment": "older room invite link"},
)


def app_site_association(team_id: str | None) -> dict | None:
    """The association file for a team ID, or None when it is not one."""
    if not team_id or not TEAM_ID_RE.match(team_id):
        return None
    return {"applinks": {"details": [{
        "appIDs": [f"{team_id}.{APP_BUNDLE_ID}"],
        "components": [dict(c) for c in INVITE_COMPONENTS],
    }]}}


def _aasa() -> JSONResponse:
    body = app_site_association(os.environ.get(TEAM_ID_ENV, "").strip())
    if body is None:
        raise HTTPException(status_code=404, detail="Not found.")
    return JSONResponse(body, media_type="application/json",
                        headers={"Cache-Control": "max-age=3600"})


def _html(file: Path) -> FileResponse:
    if not file.is_file():
        raise HTTPException(status_code=404, detail="Not found.")
    return FileResponse(file, media_type="text/html",
                        headers={"Cache-Control": "no-cache"})


def _app_page(file: Path, canonical_path: str):
    """The app's page for a fixed path, its canonical link and og:url naming
    that path rather than the root, so the page is not read as a copy of it."""

    def handler() -> HTMLResponse:
        if not file.is_file():
            raise HTTPException(status_code=404, detail="Not found.")
        html = file.read_text(encoding="utf-8")
        url = SITE_ORIGIN + canonical_path
        html = html.replace(f'<link rel="canonical" href="{SITE_ORIGIN}/" />',
                            f'<link rel="canonical" href="{url}" />', 1)
        html = html.replace(f'<meta property="og:url" content="{SITE_ORIGIN}/" />',
                            f'<meta property="og:url" content="{url}" />', 1)
        return HTMLResponse(html, headers={"Cache-Control": "no-cache"})

    return handler


def _static_page(file: Path):
    """A handler with no parameters, so no request value can choose the file."""

    def handler() -> FileResponse:
        return _html(file)

    return handler


def _moved(target: str) -> Callable[[Request], RedirectResponse]:
    """A permanent redirect to a fixed path; only the query string is the request's."""

    def handler(request: Request) -> RedirectResponse:
        query = request.url.query
        return RedirectResponse(f"{target}?{query}" if query else target, status_code=301)

    return handler


# Short install links. The App Store attributes each install to the provider
# token and the campaign tag; a ct query that is not a short lowercase tag
# falls back to the path's own tag, so the query cannot shape the target.
APP_STORE_URL = "https://apps.apple.com/app/id6833598710"
APP_STORE_PROVIDER = "129785150"
# Each short path is a channel typed off a slide; its tag is what the
# campaign report shows.
APP_LINKS = {"/app": "app-link", "/ios": "ios-link", "/tt": "tiktok", "/xhs": "xhs"}
CAMPAIGN_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")


def app_store_link(ct: str | None, default: str = "app-link") -> str:
    tag = ct if isinstance(ct, str) and CAMPAIGN_RE.fullmatch(ct) else default
    return f"{APP_STORE_URL}?pt={APP_STORE_PROVIDER}&ct={tag}"


def _app_link(default: str):
    def handler(ct: str | None = None) -> RedirectResponse:
        return RedirectResponse(app_store_link(ct, default), status_code=302,
                                headers={"Cache-Control": "no-store"})

    return handler


def register_support(app, dist: Path) -> None:
    """The API route and the page routes; call before the static mount,
    whose catch-all would otherwise answer ``/support`` with a 404."""

    pages = APIRouter()
    for name in INFO_PAGES:
        handler = _app_page(dist / "index.html", f"/{name}")
        for path in (f"/{name}", f"/{name}/"):
            pages.add_api_route(path, handler, methods=["GET", "HEAD"], include_in_schema=False)
    for path, rel in {**RULES_PAGES, **REPORT_PAGES, **BENCH_PAGES, **guide_pages(dist)}.items():
        for variant in (path, path + "/"):
            pages.add_api_route(variant, _static_page(dist / rel), methods=["GET", "HEAD"],
                                include_in_schema=False)
    for path, target in MOVED_PAGES.items():
        for variant in (path, path + "/"):
            pages.add_api_route(variant, _moved(target), methods=["GET", "HEAD"],
                                include_in_schema=False)
    for path in AASA_PATHS:
        pages.add_api_route(path, _aasa, methods=["GET", "HEAD"], include_in_schema=False)
    for path, tag in APP_LINKS.items():
        for variant in (path, path + "/"):
            pages.add_api_route(variant, _app_link(tag), methods=["GET", "HEAD"],
                                include_in_schema=False)
    app.include_router(router)
    app.include_router(pages)

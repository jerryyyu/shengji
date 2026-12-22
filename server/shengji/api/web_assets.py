"""HTTP negotiation for precompressed web assets, and the ladder pages' tags."""

import re
from pathlib import Path

from fastapi.responses import HTMLResponse, Response
from starlette.types import Scope

from .support import SITE_ORIGIN

# the first prefix a ladder path has names the page
LADDER_TITLES = (("ladder/start", "Build a bot"), ("ladder/bots/", "Bot"), ("ladder/games/", "Replay"),
                 ("ladder", "Bot ladder"))


def _quality(params: str) -> float:
    quality = 1.0
    for param in params.split(";"):
        key, _, number = param.strip().partition("=")
        if key == "q":
            try:
                quality = float(number)
            except ValueError:
                quality = 0.0
    return quality


def accepted_encodings(scope: Scope) -> set[str]:
    """The content codings an Accept-Encoding header allows (q > 0)."""
    accepted: set[str] = set()
    for name, value in scope.get("headers", ()):
        if name != b"accept-encoding":
            continue
        for item in value.decode("latin-1").split(","):
            coding, _, params = item.strip().partition(";")
            if coding and _quality(params) > 0:
                accepted.add(coding.strip().lower())
    return accepted


def ladder_page(shell: Path, path: str) -> Response:
    """``shell`` as the ladder page at ``path``, under its own title and
    address: the replay player's shell is index.html, whose tags name the
    home page. The page's script adds the bot's or the teams' names."""
    try:
        page = shell.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return Response(status_code=404, headers={"Cache-Control": "no-store"})
    title = next(name for prefix, name in LADDER_TITLES if path.startswith(prefix))
    page = re.sub(r"<title>[^<]*</title>", f"<title>{title} · Sheng Ji</title>", page, count=1)
    page = re.sub(r'(<link rel="canonical" href="|<meta property="og:url" content=")[^"]*',
                  rf"\g<1>{SITE_ORIGIN}/{path.rstrip('/')}", page)
    return HTMLResponse(page, headers={"Cache-Control": "no-store", "X-Robots-Tag": "noindex"})

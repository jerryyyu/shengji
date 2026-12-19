"""HTTP negotiation for precompressed web assets."""

from starlette.types import Scope


def accepted_encodings(scope: Scope) -> set[str]:
    """The content codings an ``Accept-Encoding`` header allows (q > 0)."""
    accepted = set()
    for name, value in scope.get("headers", ()):
        if name != b"accept-encoding":
            continue
        for item in value.decode("latin-1").split(","):
            coding, _, params = item.strip().partition(";")
            q = 1.0
            for param in params.split(";"):
                key, _, number = param.strip().partition("=")
                if key == "q":
                    try:
                        q = float(number)
                    except ValueError:
                        q = 0.0
            if coding and q > 0:
                accepted.add(coding.strip().lower())
    return accepted

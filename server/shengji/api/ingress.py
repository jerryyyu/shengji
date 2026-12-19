"""Client address for per-address budgets and ladder network tags."""
from __future__ import annotations

import ipaddress
import os

from starlette.requests import HTTPConnection


def client_ip(request: HTTPConnection) -> str:
    """Share one address policy across HTTP and WebSocket budgets.

    The Fly HTTP service overwrites this field. Direct listeners have no
    trusted proxy. An ambiguous stamp falls back to the transport peer.
    """
    peer = request.client.host if request.client else "unknown"
    if os.environ.get("FLY_APP_NAME"):
        stamps = request.headers.getlist("fly-client-ip")
        if len(stamps) == 1 and "%" not in stamps[0]:
            try:
                address = ipaddress.ip_address(stamps[0].strip())
            except ValueError:
                return peer
            if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
                return str(address.ipv4_mapped)
            return str(address)
    return peer

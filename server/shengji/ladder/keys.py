"""Ladder API keys and the network tags that stand for an anonymous owner.

A key is ``osj_`` plus 32 random bytes in URL-safe base64; the prefix lets a
secret scanner recognise a leaked one. Only its SHA-256 is stored and a key
is found by that hash. Rotating revokes every older key in the same step.

No function here logs a key, and no exception carries one: a malformed key
is simply not found.

Registration has no account, so a bot's owner is identified for
anti-collusion only by ``ip_tag``: a truncated HMAC of the IPv4 /24 (IPv6
/48) the request came from, under a server secret. The address itself is
never kept.
"""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import logging
import secrets

from .store import Bot, LadderStore

KEY_PREFIX = "osj_"
KEY_BYTES = 32
# hex characters kept from an ip tag's HMAC: 64 bits
TAG_HEX = 16
IPV4_PREFIX = 24
IPV6_PREFIX = 48

log = logging.getLogger(__name__)


def new_key() -> str:
    return KEY_PREFIX + secrets.token_urlsafe(KEY_BYTES)


def new_bot_id() -> str:
    return "b_" + secrets.token_hex(6)


def key_hash(key: str) -> str:
    """SHA-256 hex of the key. Any string hashes; none raises."""
    return hashlib.sha256(key.encode("utf-8", "surrogatepass")).hexdigest()


def bearer(authorization: str | None) -> str | None:
    """The key in an ``Authorization: Bearer`` header, or None."""
    if not authorization:
        return None
    scheme, _, token = authorization.partition(" ")
    token = token.strip()
    if scheme.lower() != "bearer" or not token.startswith(KEY_PREFIX):
        return None
    return token


def register(store: LadderStore, *, name: str, description: str, reg_tag: str) -> tuple[Bot, str]:
    """A new remote bot and its key. The key is returned once and never
    stored; ``store.NameTaken`` propagates when the name is held."""
    key = new_key()
    bot = store.create_bot(bot_id=new_bot_id(), name=name, description=description, reg_tag=reg_tag,
                           key_hash=key_hash(key))
    log.info("ladder bot registered bot=%s", bot.id)
    return bot, key


def lookup(store: LadderStore, key: str | None) -> Bot | None:
    """The bot an unrevoked key belongs to; None for anything else."""
    if not key or not key.startswith(KEY_PREFIX):
        return None
    return store.bot_for_key_hash(key_hash(key))


def rotate(store: LadderStore, bot_id: str) -> str:
    """A new key for the bot; every older one stops working at once."""
    key = new_key()
    store.rotate_key(bot_id, key_hash(key))
    log.info("ladder key rotated bot=%s", bot_id)
    return key


def ip_tag(ip: str, secret: bytes) -> str:
    """The owner tag of a client address: HMAC-SHA256 of its /24 (IPv4) or
    /48 (IPv6) network under ``secret``, truncated. An address that does not
    parse is tagged as one shared unknown network."""
    try:
        addr = ipaddress.ip_address(ip.strip())
    except ValueError:
        network = "unknown"
    else:
        if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
            addr = addr.ipv4_mapped
        bits = IPV4_PREFIX if addr.version == 4 else IPV6_PREFIX
        network = str(ipaddress.ip_network(f"{addr}/{bits}", strict=False))
    return hmac.new(secret, network.encode("ascii"), hashlib.sha256).hexdigest()[:TAG_HEX]

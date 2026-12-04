"""URL shortener core logic (see docs/url-shortener.md for the full design).

Short codes come from a counter encoded in base62, so two generated codes can never collide, and a generated
code is skipped if a custom alias already took that text. In a real system the counter would be a database
sequence or a range of ids handed out to each server. This class is safe to share between threads.
"""

import math
import re
import threading
import time
from dataclasses import dataclass
from urllib.parse import urlparse

from .base62 import encode

ALIAS = re.compile(r"[A-Za-z0-9_-]{3,30}")  # used with fullmatch: "$" would also accept a trailing newline
RESERVED_ALIASES = frozenset({"api", "admin", "static", "login", "logout", "health", "status", "about", "help"})
UNSAFE_CHARACTERS = re.compile(r"[\x00-\x20\x7f-\x9f]")  # spaces, line breaks and other control characters
MAX_URL_LENGTH = 2048


class AliasTaken(Exception):
    pass


class NotFound(Exception):
    pass


@dataclass
class Entry:
    url: str
    expires_at: float | None
    clicks: int = 0


class Shortener:
    def __init__(self, clock=None, start_id: int = 1_000_000):
        self.clock = clock or time.time
        self.counter = start_id  # starting high gives codes a reasonable minimum length
        self.entries: dict[str, Entry] = {}
        self._lock = threading.Lock()

    @staticmethod
    def validate_url(url: str) -> str:
        """Accept only plain http(s) links. This blocks javascript: and data: links, header injection through
        line breaks (the URL ends up in a Location header) and the "https://trusted.com@evil.com" trick."""
        if not isinstance(url, str):
            raise ValueError("a URL must be text")
        url = url.strip()
        if len(url) > MAX_URL_LENGTH:
            raise ValueError(f"URLs can be at most {MAX_URL_LENGTH} characters")
        if UNSAFE_CHARACTERS.search(url):
            raise ValueError("URLs cannot contain spaces, line breaks or control characters")
        try:
            parsed = urlparse(url)
            host, _ = parsed.hostname, parsed.port  # reading .port raises ValueError for a bad port
        except ValueError:
            raise ValueError("malformed URL") from None
        if parsed.scheme not in ("http", "https") or not host:
            raise ValueError("only http(s) URLs with a host name are accepted")
        if parsed.username is not None or parsed.password is not None:
            raise ValueError("URLs with embedded credentials are refused")
        return url

    def _expired(self, entry: Entry) -> bool:
        return entry.expires_at is not None and self.clock() >= entry.expires_at

    def create(self, url: str, alias: str | None = None, ttl_seconds: float | None = None) -> str:
        url = self.validate_url(url)
        if ttl_seconds is not None and not (math.isfinite(ttl_seconds) and ttl_seconds > 0):
            raise ValueError("ttl_seconds must be a positive number (leave it out for a link that never expires)")
        if alias is not None and (not isinstance(alias, str) or not ALIAS.fullmatch(alias) or alias.lower() in RESERVED_ALIASES):
            raise ValueError("alias must be 3-30 letters, digits, - or _, and not a reserved word")
        with self._lock:
            if alias is not None:
                existing = self.entries.get(alias)
                if existing is not None and not self._expired(existing):
                    raise AliasTaken(alias)
                code = alias  # an expired link's name is free to use again
            else:
                while True:
                    self.counter += 1
                    code = encode(self.counter)
                    if code not in self.entries:  # skip a name that a custom alias already took
                        break
            expires = self.clock() + ttl_seconds if ttl_seconds is not None else None
            self.entries[code] = Entry(url, expires)
        return code

    def resolve(self, code: str) -> str:
        with self._lock:
            entry = self.entries.get(code)
            if entry is None or self._expired(entry):
                raise NotFound(code)
            entry.clicks += 1
            return entry.url

    def purge_expired(self) -> int:
        """Delete expired links (a real system does this in a background job). Returns how many were removed."""
        with self._lock:
            dead = [c for c, e in self.entries.items() if self._expired(e)]
            for c in dead:
                del self.entries[c]
            return len(dead)

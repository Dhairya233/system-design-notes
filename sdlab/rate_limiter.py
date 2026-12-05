"""Token bucket rate limiter: allows short bursts but caps the long-run rate. Safe to share between threads."""

import math
import threading
import time
from collections import OrderedDict


class TokenBucket:
    def __init__(self, rate_per_second: float, burst: int, clock=time.monotonic):
        if not (math.isfinite(rate_per_second) and rate_per_second > 0) or isinstance(burst, bool) or burst < 1:
            raise ValueError("rate must be a positive number and burst at least 1")
        self.rate, self.burst, self.clock = rate_per_second, burst, clock
        self.tokens = float(burst)
        self.updated = clock()
        self._lock = threading.Lock()

    def _refill(self) -> None:
        now = self.clock()
        # max(0, ...) so a clock that steps backwards can never remove tokens or hand out negative time
        self.tokens = min(self.burst, self.tokens + max(0.0, now - self.updated) * self.rate)
        self.updated = max(self.updated, now)

    def allow(self, cost: float = 1.0) -> bool:
        if not (math.isfinite(cost) and cost > 0):
            raise ValueError("cost must be a positive number")  # a negative cost would hand out free tokens
        with self._lock:
            self._refill()
            if self.tokens >= cost:
                self.tokens -= cost
                return True
            return False

    def retry_after(self, cost: float = 1.0) -> float:
        """Seconds until `cost` tokens are available: the value for an HTTP 429 Retry-After header.
        Infinite if cost is larger than the bucket can ever hold."""
        if cost > self.burst:
            return math.inf
        with self._lock:
            self._refill()
            return max(0.0, (cost - self.tokens) / self.rate)


class PerKeyLimiter:
    """One bucket per client key, such as an IP address or API key.

    The number of remembered keys is capped (`max_keys`), because an attacker who can invent keys, for example
    by spoofing addresses, would otherwise make this dictionary grow without limit. The least recently seen
    client is forgotten first, and a forgotten client simply starts again with a full bucket."""

    def __init__(self, rate_per_second: float, burst: int, clock=time.monotonic, max_keys: int = 100_000):
        TokenBucket(rate_per_second, burst, clock)  # validates the arguments
        if max_keys < 1:
            raise ValueError("max_keys must be at least 1")
        self.args, self.clock, self.max_keys = (rate_per_second, burst), clock, max_keys
        self.buckets: OrderedDict[str, TokenBucket] = OrderedDict()
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        with self._lock:
            bucket = self.buckets.get(key)
            if bucket is None:
                bucket = self.buckets[key] = TokenBucket(*self.args, clock=self.clock)
                while len(self.buckets) > self.max_keys:
                    self.buckets.popitem(last=False)
            else:
                self.buckets.move_to_end(key)
        return bucket.allow()

    def retry_after(self, key: str) -> float:
        with self._lock:
            bucket = self.buckets.get(key)
        return 0.0 if bucket is None else bucket.retry_after()

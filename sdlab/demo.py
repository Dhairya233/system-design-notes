"""`python -m sdlab` prints measurements of the building blocks, using fixed seeds and a fake clock."""

import hashlib
import random
from collections import Counter

from .consistent_hash import Ring
from .lru import LRUCache
from .rate_limiter import TokenBucket
from .shortener import AliasTaken, Shortener


def section(title: str) -> None:
    print(f"\n== {title} ==")


def short_codes() -> None:
    section("Short codes: a counter written in base62")
    shortener = Shortener()
    for _ in range(3):
        code = shortener.create("https://example.com/some/very/long/path?with=query")
        print(f"  counter {shortener.counter:>9,} -> {code}")
    print(f"  7 characters hold 62^7 = {62**7:,} codes; the {6_000_000_000:,} links of five years need only 6.")
    shortener.create("https://example.com/talk", alias="my-talk")
    try:
        shortener.create("https://example.com/other", alias="my-talk")
    except AliasTaken:
        print("  second 'my-talk' alias -> refused (AliasTaken)")
    for bad in ("javascript:alert(1)", "https://trusted.com@evil.example/", "https://a.example/\r\nSet-Cookie: x=1"):
        try:
            shortener.create(bad)
        except ValueError as exc:
            print(f"  {bad!r:46} -> refused: {exc}")


def hashing() -> None:
    section("Consistent hashing: adding a 6th server to 5")
    keys = [f"user:{i}" for i in range(20_000)]
    ring = Ring([f"s{i}" for i in range(5)], vnodes=150)
    before = {k: ring.get(k) for k in keys}
    load = Counter(before.values())
    print(f"  load per server before: min {min(load.values()):,}, max {max(load.values()):,} (ideal {len(keys) // 5:,})")
    ring.add("s5")
    moved = sum(before[k] != ring.get(k) for k in keys) / len(keys)

    def digest(k):
        return int(hashlib.md5(k.encode(), usedforsecurity=False).hexdigest(), 16)

    naive = sum(digest(k) % 5 != digest(k) % 6 for k in keys) / len(keys)
    print(f"  keys that move with a ring:       {moved:6.1%}   (ideal 1/6 = {1 / 6:.1%})")
    print(f"  keys that move with hash % n:     {naive:6.1%}")
    print(f"  3 replicas of 'user:42' live on:  {ring.get_n('user:42', 3)}")


def limiter() -> None:
    section("Token bucket: 2 requests per second, bursts of up to 5")
    now = [0.0]
    bucket = TokenBucket(2, 5, clock=lambda: now[0])
    line = []
    for step in range(10):
        ok = bucket.allow()
        line.append("ALLOW" if ok else "deny ")
        if step == 5:
            wait = bucket.retry_after()
    print("  10 requests at t=0.0:  " + " ".join(line))
    print(f"  the next one must wait {wait:.1f} s (Retry-After)")
    now[0] += 1.0
    print(f"  after 1 second, 3 more requests:  {[bucket.allow() for _ in range(3)]}")


def caching() -> None:
    section("LRU cache hit rate: 200,000 requests for 100,000 links (a few are very popular)")
    rng = random.Random(1)  # nosec B311 - reproducible simulation, not security
    n, total = 100_000, 200_000
    weights = [1 / (rank + 1) for rank in range(n)]  # Zipf: the 10th most popular link is 10x rarer than the 1st
    requests = rng.choices(range(n), weights=weights, k=total)
    print("  cache size (share of all links)   hit rate")
    for share in (0.01, 0.05, 0.10, 0.20):
        cache = LRUCache(int(n * share))
        for key in requests:
            if cache.get(key) is None:
                cache.put(key, key)
        print(f"  {share:>8.0%} ({int(n * share):>6,} entries)         {cache.hit_rate:7.1%}")
    print("  (assumption: Zipf popularity with exponent 1; real traffic must be measured) ")


def main() -> None:
    short_codes()
    hashing()
    limiter()
    caching()


if __name__ == "__main__":
    main()

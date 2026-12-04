# Concepts I can explain from the code in this repo

| Concept | Where to see it | One-line explanation |
|---|---|---|
| Capacity estimation | `docs/*.md` section 2 | Turn "100M per month" into per-second load so design choices have numbers behind them. |
| Cache eviction (LRU) | `sdlab/lru.py` | Dict for lookup plus linked list for order gives O(1) get and put. |
| Consistent hashing | `sdlab/consistent_hash.py` | Adding a server moves about 1/n of the keys, not nearly all of them. |
| Rate limiting | `sdlab/rate_limiter.py` | Token bucket: refill at a steady rate, spend one per request, allow bursts up to the bucket size. |
| Unique ID generation | `sdlab/shortener.py` | Counter plus base62 cannot collide; blocks of ids avoid a single hot counter. |
| Input validation as security | `sdlab/shortener.py` | Only http(s) URLs, so a short link can never run script. |
| Latency vs consistency trade-offs | `docs/chat-system.md` | Order per conversation, not globally; at-least-once delivery with de-duplication. |
| Thread safety | `sdlab/lru.py`, `sdlab/shortener.py`, `sdlab/rate_limiter.py` | A lock around every operation that reads then writes shared state; the tests race 8 threads against each. |
| Bounded memory | `sdlab/rate_limiter.py` | A per-client map that grows with attacker-chosen keys is a denial-of-service bug, so it is capped. |
| Replication placement | `sdlab/consistent_hash.py` (`get_n`) | The next n different servers clockwise from a key hold its replicas. |

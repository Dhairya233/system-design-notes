# Design: URL shortener

## 1. What it must do
- Turn a long URL into a short code, and redirect the short code to the long URL.
- Optional custom alias and expiry time. Count clicks.
- Redirects must be fast and almost always available. Creating links can be slower.

Out of scope here: user accounts, analytics dashboards, abuse review.

## 2. Estimates (assumptions, so the numbers can be checked)
| Item | Assumption | Result |
|---|---|---|
| New links | 100 million per month (a 30-day month is 2.59e6 s) | 100e6 / 2.59e6 s ≈ 38.6, about **39 writes/s** |
| Read to write ratio | 100 : 1 | ≈ **3,900 reads/s**, peak about 3x ≈ **12,000 reads/s** |
| Links after 5 years | 100e6 x 12 x 5 | **6 billion** |
| Row size | about 500 bytes (code, URL, dates, counters) | 6e9 x 500 B ≈ **3 TB** |
| Code length | 7 base62 characters | 62^7 ≈ **3.5 trillion** codes, so 6 billion uses about 0.2%. (A plain counter reaches 6 billion in 6 characters, since 62^6 ≈ 57 billion; the 7th leaves 60x room to grow or to scramble the ids.) |

Reading is the hard part, writing is easy. That points to caching and read replicas.

## 3. Architecture
```mermaid
flowchart LR
    U[Browser] --> LB[Load balancer]
    LB --> A1[App server 1]
    LB --> A2[App server 2]
    A1 --> C[(Cache: hot codes)]
    A2 --> C
    C -- miss --> R[(DB read replica)]
    A1 -- create --> P[(DB primary)]
    P -- replication --> R
    A1 -. get id range .-> ID[ID allocator]
```

```mermaid
sequenceDiagram
    participant B as Browser
    participant A as App server
    participant C as Cache
    participant D as Database replica
    B->>A: GET /4C93
    A->>C: get 4C93
    alt cache hit
        C-->>A: long URL
    else cache miss
        C-->>A: nothing
        A->>D: read 4C93
        D-->>A: long URL, expiry
        A->>C: put 4C93 (LRU)
    end
    A-->>B: 302 Location: long URL
```

**Redirect path:** app server checks the cache by code. On a hit it answers at once. On a miss it reads the database, fills the cache and answers. Use HTTP 302 (not 301) when click counts or expiry matter, because browsers cache a 301 for ever.

**Create path:** validate the URL (only http and https, length limit, so `javascript:` links are refused), get a unique number, encode it in base62, store it.

## 4. Key decisions and why
| Decision | Choice | Alternative and why not |
|---|---|---|
| How to make the code | Counter encoded in base62 | Random code: needs a collision check on every write. Hash of the URL: the same URL always gives one code, and truncating the hash causes collisions. |
| Where the counter lives | Each app server takes a block of, say, 10,000 ids from the database and hands them out locally | One global counter in the database becomes a bottleneck. Blocks mean a crashed server wastes at most one block, which is fine because the code space is huge. |
| Guessable codes | Sequential codes can be enumerated. If links must be private, shuffle the counter with a reversible permutation (or add random characters). | Accepting it is fine for public links. |
| Database | Key-value store, or a relational table keyed by code | 3 TB fits on one large database with replicas, so sharding by code can wait; the access pattern is plain lookup by key either way. |
| Click counting | Count in the cache or a queue and write in batches | A database write on every redirect would be 12,000 writes/s of avoidable load. |
| Cache | Least-recently-used eviction, a few GB is enough for the hot set | Caching everything wastes memory because most links are rarely opened. |

### Cache sizing (simulated, not measured)
`python -m sdlab` replays 200,000 requests for 100,000 links, assuming a few links are far more popular than the rest (Zipf distribution, exponent 1) and an LRU cache:

| Cache size (share of all links) | Hit rate |
|---|---|
| 1% | 50.5% |
| 5% | 65.9% |
| 10% | 72.4% |
| 20% | 78.2% |

The lesson is the shape, not the numbers: the first few percent of cache capacity do most of the work and each further doubling helps less. Real traffic must be measured before buying memory.

## 5. Failure modes
- **Cache down:** reads fall through to replicas; add a limit so a cache outage cannot stampede the database.
- **Primary down:** fail over to a replica; creating links is paused for seconds, redirects continue.
- **Hot link going viral:** one key gets huge traffic. Cache it in the app server memory too.
- **Abuse:** rate limit link creation per client (see `sdlab/rate_limiter.py`) and check URLs against a blocklist.

## 6. Security
| Risk | Defence in `sdlab/shortener.py` |
|---|---|
| `javascript:` and `data:` links that run script | Only `http` and `https` URLs with a host name are accepted |
| Header injection: a URL containing a line break would add its own HTTP headers to the redirect | Spaces, line breaks and control characters are refused |
| `https://trusted.com@evil.example/` looks like trusted.com but goes to evil.example | URLs with embedded credentials are refused |
| A custom alias overwriting a generated code (or the reverse) | Generated codes skip names that are taken; every code is created under one lock, so threads cannot receive the same code |
| Aliases that imitate routes such as `/admin` or `/api` | A reserved-word list |
| Links that never expire by accident | `ttl_seconds` must be positive; `0` is an error, not "forever" |
| Guessable codes | Sequential codes can be enumerated (see decision table). Use a reversible shuffle if links must be private |
| Server-side request forgery | This design never fetches the target, so it is not exposed. If you add link previews, block private and link-local addresses first |

## 7. What in this repository is real code

`sdlab/shortener.py` (code generation, aliases, expiry, URL validation), `sdlab/base62.py`, `sdlab/lru.py` (cache eviction), `sdlab/rate_limiter.py`. All tested in `tests/test_sdlab.py`.

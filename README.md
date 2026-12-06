# system-design-notes

[![CI](https://github.com/Dhairya233/system-design-notes/actions/workflows/ci.yml/badge.svg)](https://github.com/Dhairya233/system-design-notes/actions/workflows/ci.yml)
[![CodeQL](https://github.com/Dhairya233/system-design-notes/actions/workflows/codeql.yml/badge.svg)](https://github.com/Dhairya233/system-design-notes/actions/workflows/codeql.yml)
[![Python](https://img.shields.io/badge/python-3.10%2B-3776AB?logo=python&logoColor=white)](https://www.python.org)
[![Dependencies](https://img.shields.io/badge/runtime%20dependencies-none-brightgreen)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

**Two system designs I wrote, plus working, tested code for the building blocks they depend on.** The designs state their assumptions and show the arithmetic; the code (a short-link generator, a consistent-hashing ring, an LRU cache and a rate limiter) is not pseudo-code but runs, is tested under concurrency, and produces the measurements quoted in the designs. I wrote it to practise the way a system design is argued: state the assumptions, do the arithmetic, then check the building blocks with real code.

<p align="center">
  <img src="docs/demo.svg" alt="Terminal recording: short codes and URL validation, consistent hashing, a token bucket timeline, an LRU hit-rate simulation, and the test run" width="880">
</p>

<p align="center"><sub>Recorded from the real commands by <code>python scripts/record_demo.py</code>.</sub></p>

<p align="center">
  <a href="docs/walkthrough.mp4"><img src="docs/video-thumbnail.png" alt="Video walkthrough: click to play" width="640"></a>
  <br><sub>Click to play my one-minute video walkthrough (with music and sound effects).</sub>
</p>


## Contents

- [The designs](#the-designs)
- [The code](#the-code)
- [Measured results](#measured-results)
- [Quick start](#quick-start)
- [Security and robustness](#security-and-robustness)
- [Testing](#testing)
- [Project structure](#project-structure)
- [Limitations](#limitations)

## The designs

| Document | What it covers |
| --- | --- |
| [`docs/url-shortener.md`](docs/url-shortener.md) | Requirements, capacity estimates (about 39 writes/s, 12,000 reads/s at peak, about 3 TB after five years), architecture and redirect sequence diagrams, decisions with the alternatives rejected, cache sizing, failure modes, security |
| [`docs/chat-system.md`](docs/chat-system.md) | Real-time chat over WebSockets: ordering per conversation, at-least-once delivery, presence, fan-out, send sequence diagram, failure recovery, security |
| [`docs/concepts-cheatsheet.md`](docs/concepts-cheatsheet.md) | Which concept lives in which file, in one line each |

Each design follows the same structure: **what it must do, estimates, architecture, key decisions and why, failure modes, security**. The estimates list their assumptions so every number can be checked, and the tests recompute them (see [Testing](#testing)).

```mermaid
flowchart LR
    U[Browser] --> LB[Load balancer]
    LB --> A[App servers]
    A --> C[(LRU cache)]
    C -- miss --> R[(DB read replica)]
    A -- create --> P[(DB primary)]
    P -- replication --> R
    A -. id blocks .-> ID[ID allocator]
```

<p align="center"><sub>The URL shortener architecture. The redirect path is the hard part (12,000 reads/s), so it is served from the cache.</sub></p>

## The code

| Module | What it is | Used in |
| --- | --- | --- |
| [`shortener.py`](sdlab/shortener.py), [`base62.py`](sdlab/base62.py) | Collision-free short codes from a counter, custom aliases, expiry, click counts, strict URL validation | URL shortener |
| [`consistent_hash.py`](sdlab/consistent_hash.py) | Hash ring with virtual nodes and replica placement (`get_n`) | Chat gateways, caches |
| [`rate_limiter.py`](sdlab/rate_limiter.py) | Token bucket and a memory-bounded per-client limiter, with `retry_after` for HTTP 429 | Abuse protection |
| [`lru.py`](sdlab/lru.py) | O(1) LRU cache: a dict for lookup plus a doubly linked list for order | Redirect cache |

All of them are safe to share between threads, and the tests race 8 threads against each.

## Measured results

From `python -m sdlab` (fixed seeds, fake clock, so the output is repeatable):

| Question | Result |
| --- | --- |
| Adding a 6th server to 5: how many keys move? | **15.6%** with a consistent-hash ring (ideal 1/6 = 16.7%), versus **83%** with `hash(key) % n` |
| How evenly does the ring spread 20,000 keys over 5 servers? | 3,680 to 4,204 per server (ideal 4,000) |
| Token bucket, 2 requests/s with bursts of 5, 10 requests at once | 5 allowed, 5 denied, and the next one is told to wait 0.5 s |
| LRU cache hit rate for 200,000 requests over 100,000 links (simulated popularity) | 1% cache: 50.5%, 5%: 65.9%, 10%: 72.4%, 20%: 78.2% |

The cache numbers are a simulation of an assumed popularity distribution (Zipf), not measurements of real traffic. The lesson is the shape: the first few percent of cache capacity do most of the work.

## Quick start

Python 3.10 or newer. Nothing to install to run it.

```bash
python -m sdlab                  # the measurements above
pip install -r requirements.txt  # only for the tests
python -m pytest                 # 82 tests
```

```python
from sdlab.shortener import Shortener
from sdlab.consistent_hash import Ring

s = Shortener()
code = s.create("https://example.com/a/very/long/link", ttl_seconds=3600)  # e.g. '4C93'
s.resolve(code)  # the long URL, and counts a click

ring = Ring(["s1", "s2", "s3"], vnodes=150)
ring.get("user:42")  # the server that owns this key
ring.get_n("user:42", 2)  # the two servers that should hold its replicas
```

## Security and robustness

When I reviewed my first version I found real bugs, several of which contradicted claims in my own design documents. I fixed each one and added a regression test:

| Bug | Consequence | Now |
| --- | --- | --- |
| A custom alias could be overwritten by a later generated code | A user's link silently replaced by another (the doc claimed codes "can never collide") | Generated codes skip names already taken |
| The alias pattern ended in `$` | `"my-link\n"` passed validation | `fullmatch`, so a trailing newline is refused |
| URLs with `\r\n` were accepted | Header injection through the redirect's `Location` header | Spaces, line breaks and control characters refused |
| `https://trusted.com@evil.example` was accepted | A link that looks like one site but goes to another | URLs with embedded credentials refused |
| `ttl_seconds=0` meant "never expires" | A temporary link that lives forever | TTL must be a positive finite number |
| Not thread-safe | Two threads could receive the same code; clicks were lost | One lock per structure; tested with 8 threads |
| Per-client limiter kept one bucket per key forever | Memory grows without limit when an attacker invents keys | Capped at `max_keys`, least recently seen forgotten first |
| `allow(cost)` accepted negative costs and clock steps backwards | Free tokens | Cost must be positive; time never moves backwards inside the bucket |
| `base62.decode("")` returned 0 | The same value as `"0"` | Raises `ValueError` |
| Expired aliases stayed reserved forever | A name could never be reused | Expired names are free; `purge_expired()` removes them |

The design documents have a **Security** section each (threat, then defence), and the CI runs `bandit`, `pip-audit` and CodeQL. See [`SECURITY.md`](SECURITY.md).

## Testing

```bash
python -m pytest --cov        # 82 tests, 99% coverage (CI requires 95%)
ruff check . && ruff format --check .
bandit -r sdlab
pip-audit -r requirements.txt
```

Notable tests:

- **LRU against a reference model:** 5,000 random operations compared with `OrderedDict`, plus a threaded stress test that checks the dict and the linked list always agree.
- **Consistent hashing:** fair spread, only about 1/6 of keys move, keys move *only to* the new server, removing a server moves only its own keys, re-adding restores the original mapping, a pinned hash value guards against changing the hash function, and virtual-node collisions are handled.
- **Rate limiter:** burst then steady rate, the long-run rate never exceeds burst plus rate times time, a frozen clock with 8 racing threads lets exactly `burst` requests through, `retry_after` is exact.
- **The documents are tested too:** the capacity estimates are recomputed from their stated assumptions, every file mentioned in the docs exists, relative links are not broken, and every design has the standard sections and a valid diagram type. An earlier version of my URL shortener document said 100e6 / 2.6e6 ≈ 39, which is really 38.5; this test caught it, and I changed the document to use an exact 30-day month.

## Project structure

```
docs/
  url-shortener.md        design 1
  chat-system.md          design 2
  concepts-cheatsheet.md  concept to file index
sdlab/
  base62.py  shortener.py  consistent_hash.py  lru.py  rate_limiter.py
  demo.py                 the measurements (python -m sdlab)
tests/test_sdlab.py
scripts/record_demo.py    regenerates docs/demo.svg
.github/                  CI (Python 3.10, 3.12, 3.13), CodeQL, Dependabot
```

## Limitations

- The designs are paper designs: every number is an estimate from stated assumptions, and nothing here has run at scale.
- The code is single-process. A real shortener would keep the counter and the links in a database, and a real rate limiter would share its state between servers (for example in Redis).
- Sequential short codes can be enumerated. That is acceptable for public links and is discussed, with the fix, in the design.
- The cache simulation assumes a popularity distribution; real traffic must be measured.

## Development timeline

| Date | Milestone |
| --- | --- |
| 4 Dec 2026 | Design documents, base62 and the shortener |
| 5 Dec 2026 | Consistent hashing, LRU cache and rate limiter |
| 6 Dec 2026 | Tests, documentation and CI |

## License

[MIT](LICENSE)

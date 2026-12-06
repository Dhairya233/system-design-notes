import random
import re
import threading
from collections import Counter
from pathlib import Path

import pytest

from sdlab.base62 import decode, encode
from sdlab.consistent_hash import Ring, _hash
from sdlab.lru import LRUCache
from sdlab.rate_limiter import PerKeyLimiter, TokenBucket
from sdlab.shortener import AliasTaken, NotFound, Shortener

ROOT = Path(__file__).resolve().parent.parent
KNOWN_HASH = 17357267534827572588  # _hash("anything")


# ---- base62 and the shortener ----
def test_base62_roundtrip_and_known_values():
    assert encode(0) == "0" and encode(61) == "z" and encode(62) == "10"
    for n in [1, 61, 62, 3843, 3844, 10**9, 62**7 - 1]:
        assert decode(encode(n)) == n
    assert len(encode(62**7 - 1)) == 7  # seven characters cover 62^7 = 3.5 trillion codes
    with pytest.raises(ValueError):
        decode("ab!")
    with pytest.raises(ValueError):
        encode(-1)


def test_shortener_codes_are_unique_and_resolve():
    s = Shortener()
    codes = [s.create(f"https://example.com/page/{i}") for i in range(5000)]
    assert len(set(codes)) == 5000
    assert s.resolve(codes[42]) == "https://example.com/page/42"
    assert s.entries[codes[42]].clicks == 1


def test_aliases_expiry_and_validation():
    now = [1000.0]
    s = Shortener(clock=lambda: now[0])
    s.create("https://example.com/a", alias="my-link")
    with pytest.raises(AliasTaken):
        s.create("https://example.com/b", alias="my-link")
    for bad in ["ab", "has space", "x" * 31, "slash/no"]:
        with pytest.raises(ValueError):
            s.create("https://example.com", alias=bad)
    code = s.create("https://example.com/temp", ttl_seconds=60)
    assert s.resolve(code)
    now[0] += 61
    with pytest.raises(NotFound):
        s.resolve(code)
    with pytest.raises(NotFound):
        s.resolve("missing")


@pytest.mark.parametrize(
    "bad", ["javascript:alert(1)", "data:text/html,hi", "ftp://x.com/f", "not a url", "https://", "http://a.com/" + "x" * 3000]
)
def test_dangerous_or_malformed_urls_are_refused(bad):
    with pytest.raises(ValueError):
        Shortener().create(bad)


# ---- consistent hashing ----
def keys(n):
    return [f"user:{i}" for i in range(n)]


def test_ring_spreads_keys_fairly():
    ring = Ring([f"s{i}" for i in range(5)], vnodes=150)
    load = Counter(ring.get(k) for k in keys(20000))
    mean = 20000 / 5
    assert all(abs(c - mean) / mean < 0.25 for c in load.values()), load


def test_adding_a_server_moves_only_a_small_share_of_keys():
    ring = Ring([f"s{i}" for i in range(5)], vnodes=150)
    before = {k: ring.get(k) for k in keys(10000)}
    ring.add("s5")
    moved = sum(before[k] != ring.get(k) for k in before) / len(before)
    assert 0.08 < moved < 0.28  # about 1/6 is the ideal
    assert all(ring.get(k) == "s5" for k in before if before[k] != ring.get(k))  # keys only move TO the new server
    # compare with naive modulo hashing: most keys move
    import hashlib

    def h(k):
        return int(hashlib.md5(k.encode()).hexdigest(), 16)

    naive = sum(h(k) % 5 != h(k) % 6 for k in before) / len(before)
    assert naive > 0.7


def test_removing_a_server_only_moves_its_own_keys():
    ring = Ring([f"s{i}" for i in range(5)])
    before = {k: ring.get(k) for k in keys(5000)}
    ring.remove("s2")
    for k, owner in before.items():
        if owner != "s2":
            assert ring.get(k) == owner
        else:
            assert ring.get(k) != "s2"


def test_empty_ring_and_idempotent_add():
    with pytest.raises(LookupError):
        Ring().get("x")
    r = Ring(["a"], vnodes=10)
    r.add("a")
    assert len(r._points) == 10


# ---- token bucket ----
def test_burst_then_steady_rate():
    now = [0.0]
    b = TokenBucket(rate_per_second=2, burst=5, clock=lambda: now[0])
    assert [b.allow() for _ in range(6)] == [True] * 5 + [False]
    now[0] += 1.0  # two tokens refill
    assert [b.allow() for _ in range(3)] == [True, True, False]
    now[0] += 1000  # the bucket never holds more than the burst size
    assert sum(b.allow() for _ in range(10)) == 5


def test_each_client_has_its_own_bucket():
    now = [0.0]
    lim = PerKeyLimiter(1, 2, clock=lambda: now[0])
    assert [lim.allow("a") for _ in range(3)] == [True, True, False]
    assert lim.allow("b") is True


def test_invalid_limits_rejected():
    with pytest.raises(ValueError):
        TokenBucket(0, 1)


# ---- LRU ----
def test_lru_evicts_the_least_recently_used():
    c = LRUCache(2)
    c.put("a", 1), c.put("b", 2)
    assert c.get("a") == 1  # "a" is now the most recent
    c.put("c", 3)  # evicts "b"
    assert c.get("b") is None and c.get("a") == 1 and c.get("c") == 3
    c.put("a", 10)
    assert c.get("a") == 10 and len(c) == 2


def test_lru_matches_a_simple_reference_model():
    from collections import OrderedDict

    rng = random.Random(3)
    cache, model = LRUCache(8), OrderedDict()
    for _ in range(5000):
        k = rng.randrange(20)
        if rng.random() < 0.5:
            v = rng.random()
            cache.put(k, v)
            model[k] = v
            model.move_to_end(k)
            if len(model) > 8:
                model.popitem(last=False)
        else:
            got = cache.get(k)
            assert got == model.get(k)
            if k in model:
                model.move_to_end(k)
    assert cache.keys_most_recent_first() == list(reversed(model))
    assert cache.hits + cache.misses > 0


# =============================================================================================
# Bugs found by review, each with a regression test
# =============================================================================================
def test_a_custom_alias_can_never_be_overwritten_by_a_generated_code():
    """Used to be a bug: alias '4C93' was free to be generated later, silently replacing the user's link."""
    s = Shortener()
    first_generated = encode(s.counter + 1)
    s.create("https://example.com/mine", alias=first_generated if len(first_generated) >= 3 else "abc")
    s.create("https://example.com/other")
    for _ in range(5):
        s.create("https://example.com/more")
    assert s.resolve(first_generated) == "https://example.com/mine"  # still the alias owner's link
    codes = list(s.entries)
    assert len(codes) == len(set(codes)) == 7  # alias + 1 + 5, nothing lost


def test_alias_with_a_trailing_newline_is_refused():
    """Used to be a bug: the pattern ended in "$", which also matches just before a trailing newline."""
    s = Shortener()
    for bad in ["my-link\n", "my-link\r\n", "\nmy-link", "my link", "my-link ", "ab", "x" * 31, "slash/no", "é-é-é", "", 5]:
        with pytest.raises(ValueError):
            s.create("https://example.com", alias=bad)


def test_reserved_words_cannot_be_used_as_aliases():
    for word in ["api", "admin", "ADMIN", "Login", "static"]:
        with pytest.raises(ValueError, match="reserved"):
            Shortener().create("https://example.com", alias=word)


@pytest.mark.parametrize("ttl", [0, -5, float("nan"), float("inf"), float("-inf")])
def test_ttl_must_be_a_positive_finite_number(ttl):
    """Used to be a bug: ttl_seconds=0 silently meant 'never expires'."""
    with pytest.raises(ValueError, match="ttl_seconds"):
        Shortener().create("https://example.com", ttl_seconds=ttl)


def test_expiry_boundaries_purging_and_reusing_a_name():
    now = [100.0]
    s = Shortener(clock=lambda: now[0])
    s.create("https://example.com/a", alias="temp-link", ttl_seconds=10)
    s.create("https://example.com/b", alias="forever")
    now[0] = 109.999
    assert s.resolve("temp-link") == "https://example.com/a"
    now[0] = 110.0  # the expiry instant itself counts as expired
    with pytest.raises(NotFound):
        s.resolve("temp-link")
    s.create("https://example.com/new", alias="temp-link")  # an expired name is free again
    assert s.resolve("temp-link") == "https://example.com/new"
    s.create("https://example.com/c", ttl_seconds=1)
    now[0] += 5
    assert s.purge_expired() == 1 and len(s.entries) == 2
    assert s.purge_expired() == 0
    with pytest.raises(AliasTaken):
        s.create("https://example.com/x", alias="forever")


@pytest.mark.parametrize(
    "bad",
    [
        "https://a.example/ok\r\nSet-Cookie: session=evil",  # header injection through the Location header
        "https://a.example/\nx",
        "https://a.example/with space",
        "https://a.example/\x00",
        "https://trusted.com@evil.example/",  # looks like trusted.com but goes to evil.example
        "https://user:pass@a.example/",
        "https://a.example:notaport/",
        "https://a.example:99999999/",
        "http://[::1",
        "//a.example/path",
        "https:///path",
        "https:",
        "HTTPS_x://a.example",
        "javascript://a.example/%0aalert(1)",
        "vbscript:msgbox(1)",
        "file:///etc/passwd",
        "",
        "   ",
        None,
        5,
        b"https://a.example",
    ],
)
def test_more_dangerous_or_malformed_urls_are_refused(bad):
    with pytest.raises(ValueError):
        Shortener().create(bad)


@pytest.mark.parametrize(
    "good",
    [
        "http://a.example",
        "HTTPS://A.EXAMPLE/Path?q=1#frag",
        "https://a.example:8443/x",
        "http://[2001:db8::1]/x",
        "https://xn--bcher-kva.example/",
        "https://a.example/%E2%9C%93",
    ],
)
def test_ordinary_urls_are_accepted_and_trimmed(good):
    s = Shortener()
    assert s.resolve(s.create("  " + good + "  ")) == good


def test_the_url_length_limit_is_exact():
    base = "https://a.example/"
    assert Shortener.validate_url(base + "x" * (2048 - len(base))) is not None
    with pytest.raises(ValueError):
        Shortener.validate_url(base + "x" * (2049 - len(base)))


def test_shortener_is_safe_to_share_between_threads():
    """Used to be a bug: two threads could read the same counter value and be given the same code."""
    s = Shortener()
    codes, errors = [], []

    def work():
        try:
            for i in range(500):
                codes.append(s.create(f"https://example.com/{i}"))
        except Exception as exc:  # noqa: BLE001 - the test reports any failure
            errors.append(exc)

    threads = [threading.Thread(target=work) for _ in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert errors == [] and len(codes) == 4000 and len(set(codes)) == 4000
    hit = [threading.Thread(target=lambda: [s.resolve(codes[0]) for _ in range(500)]) for _ in range(8)]
    [t.start() for t in hit]
    [t.join() for t in hit]
    assert s.entries[codes[0]].clicks == 4000  # no click was lost


# ---- base62 ----
def test_base62_edge_cases():
    with pytest.raises(ValueError):
        decode("")  # used to return 0, the same as "0"
    for bad in (3.0, True, "1", None):
        with pytest.raises(TypeError):
            encode(bad)
    with pytest.raises(TypeError):
        decode(5)
    assert decode("0") == 0 and decode("00") == 0 and encode(decode("zzzzzzzzzz")) == "zzzzzzzzzz"
    for n in random.Random(1).sample(range(10**15), 200):
        assert decode(encode(n)) == n
    assert encode(5) < encode(6) and len(encode(62**3 - 1)) == 3  # same-length codes sort like their numbers


# ---- consistent hashing ----
def test_ring_mapping_is_stable_across_runs():
    """The ring must give the same answer on every machine and every run, or servers would disagree about
    who owns a key. (Python's built-in hash() changes between runs; md5 does not.)"""
    ring = Ring(["a", "b", "c"], vnodes=50)
    assert [ring.get(f"key{i}") for i in range(8)] == [ring.get(f"key{i}") for i in range(8)]
    assert Ring(["c", "a", "b"], vnodes=50).get("key3") == ring.get("key3")  # insertion order does not matter
    assert _hash("anything") == KNOWN_HASH  # pinned: changing the hash function would remap every key in production


def test_ring_validation_and_get_n():
    for bad in (0, -1, 1.5, True, None):
        with pytest.raises((ValueError, TypeError)):
            Ring(["a"], vnodes=bad)
    ring = Ring([f"s{i}" for i in range(5)], vnodes=100)
    for key in keys(200):
        three = ring.get_n(key, 3)
        assert len(three) == len(set(three)) == 3 and three[0] == ring.get(key)  # distinct, primary first
    assert len(ring.get_n("k", 10)) == 5  # cannot return more servers than exist
    with pytest.raises(ValueError):
        ring.get_n("k", 0)
    with pytest.raises(LookupError):
        Ring().get_n("k", 1)


def test_removing_and_readding_a_server_restores_the_original_mapping():
    ring = Ring([f"s{i}" for i in range(4)], vnodes=80)
    before = {k: ring.get(k) for k in keys(3000)}
    ring.remove("s1")
    ring.remove("s1")  # removing twice is harmless
    ring.add("s1")
    assert {k: ring.get(k) for k in before} == before
    assert len(ring._points) == len(set(ring._points)) == 4 * 80 and ring.nodes == {"s0", "s1", "s2", "s3"}


def test_a_single_server_ring_and_hash_collisions(monkeypatch):
    solo = Ring(["only"])
    assert {solo.get(k) for k in keys(50)} == {"only"}
    monkeypatch.setattr("sdlab.consistent_hash._hash", lambda value: 7)  # every virtual node collides
    ring = Ring(["a", "b"], vnodes=3)
    assert ring.get("x") == "a" and ring._points == [7]  # the first server keeps the point; nothing is corrupted
    ring.remove("b")  # b owns no point, so removing it must not delete a's
    assert ring.get("x") == "a" and ring.nodes == {"a"}


# ---- token bucket ----
@pytest.mark.parametrize("rate", [0, -1, float("nan"), float("inf")])
def test_bucket_rejects_unusable_rates(rate):
    with pytest.raises(ValueError):
        TokenBucket(rate, 1)
    with pytest.raises(ValueError):
        TokenBucket(1, 0)


def test_cost_must_be_positive_and_large_costs_are_handled():
    now = [0.0]
    b = TokenBucket(1, 5, clock=lambda: now[0])
    for bad in (0, -1, float("nan")):
        with pytest.raises(ValueError):
            b.allow(bad)  # a negative cost used to add free tokens
    assert b.allow(5) is True and b.allow(1) is False
    assert TokenBucket(1, 5, clock=lambda: now[0]).allow(6) is False  # more than the bucket can ever hold


def test_a_clock_that_goes_backwards_never_removes_or_invents_tokens():
    now = [100.0]
    b = TokenBucket(1, 5, clock=lambda: now[0])
    assert b.allow(3)
    now[0] = 50.0  # the clock jumps back
    assert b.tokens == 2.0 and b.allow(2) and not b.allow(1)
    now[0] = 52.0  # time moves on from the earlier reading, but not past it
    assert not b.allow(1)
    now[0] = 101.0
    assert b.allow(1)


def test_retry_after_says_when_the_next_request_will_pass():
    now = [0.0]
    b = TokenBucket(2, 3, clock=lambda: now[0])
    assert b.retry_after() == 0.0
    [b.allow() for _ in range(3)]
    assert b.retry_after() == pytest.approx(0.5)
    now[0] += 0.25
    assert b.retry_after() == pytest.approx(0.25)
    assert b.retry_after(4) == float("inf")
    now[0] += b.retry_after()
    assert b.allow() is True  # waiting exactly as told is enough


def test_long_run_rate_is_capped_even_under_constant_pressure():
    now = [0.0]
    b = TokenBucket(rate_per_second=10, burst=20, clock=lambda: now[0])
    allowed = 0
    for _ in range(1000):  # 1000 attempts every 0.1 s for 100 s
        allowed += b.allow()
        now[0] += 0.1
    assert allowed <= 20 + 10 * 100  # never more than the burst plus rate x time


def test_the_limiter_is_safe_to_share_between_threads():
    now = [0.0]  # a frozen clock: exactly `burst` requests may ever pass, however many threads race
    b = TokenBucket(1, 50, clock=lambda: now[0])
    passed = []
    threads = [threading.Thread(target=lambda: passed.extend(b.allow() for _ in range(100))) for _ in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sum(passed) == 50 and len(passed) == 800


def test_per_client_limiter_memory_is_bounded():
    """Used to be a bug: one bucket per key, kept forever, so inventing keys grew memory without limit."""
    now = [0.0]
    lim = PerKeyLimiter(1, 1, clock=lambda: now[0], max_keys=100)
    for i in range(10_000):
        lim.allow(f"10.0.{i // 250}.{i % 250}")
    assert len(lim.buckets) == 100
    assert lim.allow("10.0.39.249") is False  # the most recent client is still remembered and limited
    assert lim.allow("10.0.0.0") is True  # an old client was forgotten and starts fresh
    with pytest.raises(ValueError):
        PerKeyLimiter(1, 1, max_keys=0)
    with pytest.raises(ValueError):
        PerKeyLimiter(0, 1)


def test_per_client_limiter_keeps_recently_used_clients():
    now = [0.0]
    lim = PerKeyLimiter(1, 1, clock=lambda: now[0], max_keys=2)
    lim.allow("a"), lim.allow("b")
    lim.allow("a")  # "a" is used again, so "b" is now the least recently seen
    lim.allow("c")  # evicts "b"
    assert set(lim.buckets) == {"a", "c"}
    assert lim.retry_after("a") == pytest.approx(1.0) and lim.retry_after("never-seen") == 0.0


# ---- LRU ----
def test_lru_edge_cases():
    for bad in (0, -1, 2.5, True, None):
        with pytest.raises(ValueError):
            LRUCache(bad)
    one = LRUCache(1)
    one.put("a", 1), one.put("b", 2)
    assert "a" not in one and one.get("b") == 2 and len(one) == 1
    c = LRUCache(2)
    c.put("none", None)
    assert "none" in c and c.get("none", "default") is None  # a stored None is a hit, not a miss
    assert c.hits == 1 and c.misses == 0
    assert c.get("absent", "default") == "default" and c.misses == 1


def test_lru_delete_peek_and_hit_rate():
    c = LRUCache(3)
    assert c.hit_rate == 0.0
    for k in "abc":
        c.put(k, k.upper())
    assert c.peek("a") == "A" and c.keys_most_recent_first() == ["c", "b", "a"]  # peek does not reorder
    assert c.hits == 0
    assert c.delete("b") is True and c.delete("b") is False and "b" not in c and len(c) == 2
    c.put("d", "D"), c.put("e", "E")  # room for one more after the delete, then evict the oldest ("a")
    assert c.keys_most_recent_first() == ["e", "d", "c"]
    c.get("c"), c.get("zzz")
    assert c.hit_rate == 0.5
    assert c.delete("c") and c.keys_most_recent_first() == ["e", "d"]


def test_lru_never_exceeds_its_capacity_and_stays_consistent_under_threads():
    cache = LRUCache(50)
    errors = []

    def work(seed):
        rng = random.Random(seed)
        try:
            for _ in range(3000):
                k = rng.randrange(120)
                op = rng.random()
                if op < 0.5:
                    cache.put(k, k)
                elif op < 0.9:
                    v = cache.get(k)
                    assert v is None or v == k
                else:
                    cache.delete(k)
                assert len(cache) <= 50
        except Exception as exc:  # noqa: BLE001 - the test reports any failure
            errors.append(exc)

    threads = [threading.Thread(target=work, args=(s,)) for s in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert errors == []
    order = cache.keys_most_recent_first()
    assert len(order) == len(set(order)) == len(cache) and set(order) == set(cache.map)  # list and dict agree


def test_lru_beats_random_eviction_on_skewed_traffic():
    rng = random.Random(4)
    weights = [1 / (r + 1) for r in range(1000)]
    requests = rng.choices(range(1000), weights=weights, k=20_000)
    lru = LRUCache(100)
    for k in requests:
        if lru.get(k) is None:
            lru.put(k, k)
    uniform = LRUCache(100)
    for k in (rng.randrange(1000) for _ in requests):
        if uniform.get(k) is None:
            uniform.put(k, k)
    assert lru.hit_rate > 0.5 and uniform.hit_rate < 0.15  # popular keys stay cached; uniform traffic cannot be cached well


# ---- the demo and the written designs ----
def test_demo_prints_the_measurements_the_readme_quotes(capsys):
    from sdlab import demo

    demo.main()
    out = capsys.readouterr().out
    assert "refused: URLs with embedded credentials are refused" in out
    assert "keys that move with hash % n:" in out and "ALLOW ALLOW ALLOW ALLOW ALLOW deny" in out
    moved = float(out.split("keys that move with a ring:")[1].split("%")[0])
    assert 10 < moved < 25
    rates = [float(line.split()[-1].rstrip("%")) for line in out.splitlines() if "entries)" in line]
    assert rates == sorted(rates) and len(rates) == 4  # a bigger cache never hits less


DOCS = ROOT / "docs"


def test_estimates_in_the_url_shortener_design_are_arithmetically_right():
    text = (DOCS / "url-shortener.md").read_text(encoding="utf-8")
    seconds_per_month = 30 * 86_400  # the doc's "2.59e6 s"
    assert round(100e6 / seconds_per_month) == 39 and "**39 writes/s**" in text and "2.59e6" in text
    reads = 39 * 100
    assert "3,900 reads/s" in text and 11_000 < reads * 3 < 12_500 and "12,000 reads/s" in text
    assert 100e6 * 12 * 5 == 6e9 and "**6 billion**" in text
    assert 6e9 * 500 == 3e12 and "**3 TB**" in text
    assert 3.5e12 < 62**7 < 3.6e12 and "62^7" in text
    assert len(encode(6_000_000_000)) == 6 and len(encode(62**6)) == 7  # the doc's claim about code length
    assert "0.2%" in text and 0.15 < 6e9 / 62**7 * 100 < 0.2  # 0.17%, which the doc rounds to 0.2%


def test_estimates_in_the_chat_design_are_arithmetically_right():
    text = (DOCS / "chat-system.md").read_text(encoding="utf-8")
    assert round(1e6 / 60, -2) == 16_700 and "16,700 messages/s" in text
    assert 1e6 / 50_000 == 20 and "**20 servers**" in text
    assert round(16_700 * 200 / 1e6, 1) == 3.3 and "3.3 MB/s" in text
    assert 285 < 16_700 * 86_400 * 200 / 1e9 < 295 and "290 GB/day" in text


def test_every_file_and_module_mentioned_in_the_docs_exists():
    mentioned = set()
    for doc in [*DOCS.glob("*.md"), ROOT / "README.md"]:
        for path in re.findall(r"`((?:sdlab|docs|tests)/[\w./-]+)`", doc.read_text(encoding="utf-8")):
            mentioned.add(path)
    assert len(mentioned) >= 6
    assert [p for p in mentioned if not (ROOT / p).exists()] == []


def test_relative_markdown_links_are_not_broken():
    for doc in [*DOCS.glob("*.md"), ROOT / "README.md"]:
        for target in re.findall(r"\]\((?!https?://|#|mailto:)([^)\s]+)\)", doc.read_text(encoding="utf-8")):
            assert (doc.parent / target.split("#")[0]).exists(), f"{doc.name} links to missing {target}"


def test_every_design_doc_has_the_standard_sections_and_a_valid_diagram():
    for name in ("url-shortener.md", "chat-system.md"):
        text = (DOCS / name).read_text(encoding="utf-8")
        for heading in (
            "## 1. What it must do",
            "## 2. Estimates",
            "## 3. Architecture",
            "## 4. Key decisions",
            "## 5. Failure modes",
        ):
            assert heading in text, f"{name} lacks {heading}"
        assert text.count("```") % 2 == 0  # every code fence is closed
        assert text.count("```mermaid") >= 1
        for block in re.findall(r"```mermaid\n(.*?)```", text, flags=re.S):
            assert block.split("\n", 1)[0].split()[0] in {"flowchart", "sequenceDiagram", "graph"}

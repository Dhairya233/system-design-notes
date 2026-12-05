"""Consistent hashing ring with virtual nodes.

Plain "hash(key) % number_of_servers" reshuffles almost every key when a server is added or removed.
On a ring, a key belongs to the next server clockwise, so only the keys next to the changed server move.
"""

import bisect
import hashlib


def _hash(value: str) -> int:
    # md5 is used only to spread names evenly (it is stable across runs and machines, unlike Python's hash()).
    return int.from_bytes(hashlib.md5(value.encode(), usedforsecurity=False).digest()[:8], "big")


class Ring:
    def __init__(self, nodes=(), vnodes: int = 100):
        if isinstance(vnodes, bool) or not isinstance(vnodes, int) or vnodes < 1:
            raise ValueError("vnodes must be a whole number of at least 1")
        self.vnodes = vnodes  # each server appears at many points on the ring, which evens out the load
        self._points: list[int] = []
        self._owner: dict[int, str] = {}
        self.nodes: set[str] = set()
        for n in nodes:
            self.add(n)

    def add(self, node: str) -> None:
        if node in self.nodes:
            return
        self.nodes.add(node)
        for i in range(self.vnodes):
            h = _hash(f"{node}#{i}")
            if h in self._owner:  # a 64-bit collision with another server's point: practically never, but be safe
                continue
            self._owner[h] = node
            bisect.insort(self._points, h)

    def remove(self, node: str) -> None:
        if node not in self.nodes:
            return
        self.nodes.remove(node)
        for i in range(self.vnodes):
            h = _hash(f"{node}#{i}")
            if self._owner.get(h) == node:
                del self._owner[h]
                self._points.remove(h)

    def get(self, key: str) -> str:
        if not self._points:
            raise LookupError("ring is empty")
        i = bisect.bisect(self._points, _hash(key)) % len(self._points)  # wrap around at the end
        return self._owner[self._points[i]]

    def get_n(self, key: str, n: int) -> list[str]:
        """The first n different servers clockwise from the key: where to keep n replicas of it."""
        if not self._points:
            raise LookupError("ring is empty")
        if n < 1:
            raise ValueError("n must be at least 1")
        start = bisect.bisect(self._points, _hash(key))
        found: list[str] = []
        for step in range(len(self._points)):
            owner = self._owner[self._points[(start + step) % len(self._points)]]
            if owner not in found:
                found.append(owner)
                if len(found) == min(n, len(self.nodes)):
                    break
        return found

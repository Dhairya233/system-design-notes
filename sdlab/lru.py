"""LRU cache with O(1) get and put: a dict for lookup plus a doubly linked list for recency order.
Safe to share between threads (one lock around every operation)."""

import threading


class _Node:
    __slots__ = ("key", "value", "prev", "next")

    def __init__(self, key=None, value=None):
        self.key, self.value, self.prev, self.next = key, value, None, None


class LRUCache:
    def __init__(self, capacity: int):
        if isinstance(capacity, bool) or not isinstance(capacity, int) or capacity < 1:
            raise ValueError("capacity must be a whole number of at least 1")
        self.capacity = capacity
        self.map: dict = {}
        self.head, self.tail = _Node(), _Node()  # sentinels remove all the edge cases
        self.head.next, self.tail.prev = self.tail, self.head
        self.hits = self.misses = 0
        self._lock = threading.RLock()

    def _unlink(self, n):
        n.prev.next, n.next.prev = n.next, n.prev

    def _push_front(self, n):
        n.prev, n.next = self.head, self.head.next
        self.head.next.prev = n
        self.head.next = n

    def get(self, key, default=None):
        with self._lock:
            n = self.map.get(key)
            if n is None:
                self.misses += 1
                return default
            self.hits += 1
            self._unlink(n)
            self._push_front(n)
            return n.value

    def peek(self, key, default=None):
        """Read a value without counting a hit or changing the recency order."""
        with self._lock:
            n = self.map.get(key)
            return default if n is None else n.value

    def put(self, key, value) -> None:
        with self._lock:
            n = self.map.get(key)
            if n is not None:
                n.value = value
                self._unlink(n)
                self._push_front(n)
                return
            if len(self.map) == self.capacity:
                oldest = self.tail.prev
                self._unlink(oldest)
                del self.map[oldest.key]
            n = _Node(key, value)
            self.map[key] = n
            self._push_front(n)

    def delete(self, key) -> bool:
        """Remove a key (for example when its source data changed). Returns whether it was present."""
        with self._lock:
            n = self.map.pop(key, None)
            if n is None:
                return False
            self._unlink(n)
            return True

    @property
    def hit_rate(self) -> float:
        with self._lock:
            total = self.hits + self.misses
            return self.hits / total if total else 0.0

    def __contains__(self, key):
        with self._lock:
            return key in self.map

    def __len__(self):
        with self._lock:
            return len(self.map)

    def keys_most_recent_first(self):
        with self._lock:
            n, out = self.head.next, []
            while n is not self.tail:
                out.append(n.key)
                n = n.next
            return out

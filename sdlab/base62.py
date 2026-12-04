"""Base62: short, URL-safe text for a number (digits, then upper case, then lower case letters)."""

ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
BASE = len(ALPHABET)
_INDEX = {c: i for i, c in enumerate(ALPHABET)}


def encode(n: int) -> str:
    if isinstance(n, bool) or not isinstance(n, int):
        raise TypeError("only integers can be encoded")
    if n < 0:
        raise ValueError("only non-negative integers")
    if n == 0:
        return ALPHABET[0]
    out = []
    while n:
        n, r = divmod(n, BASE)
        out.append(ALPHABET[r])
    return "".join(reversed(out))


def decode(s: str) -> int:
    if not isinstance(s, str):
        raise TypeError("only text can be decoded")
    if not s:
        raise ValueError("cannot decode an empty string")
    n = 0
    for ch in s:
        if ch not in _INDEX:
            raise ValueError(f"invalid character {ch!r}")
        n = n * BASE + _INDEX[ch]
    return n

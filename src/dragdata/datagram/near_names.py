"""Which name of one list another name stands for, when the two are written nearly alike.

For joining tables where only a name says who is meant: "ASHA TRADERS PVT LTD" in a bank statement, "Asha Traders" among
the customers. A wrong match puts an amount on somebody else, so this one is stricter than the suggestions of
``duplicates.py``, which a person decides about:

* every word that is not a trade word such as Traders needs its like in the other name, and so do trade words if both
  names have one left over: Asha Traders is neither Asha Mehta Traders nor Asha Textiles,
* a word with a digit has to be the same, because Unit 12 is not Unit 13,
* and when two different names fit about as well, neither is taken.

``scripts/measure_duplicates.py --join`` measures it. See docs/DATAGRAM_COMBINED_TABLES.md before changing a constant.
"""
from __future__ import annotations

import difflib
import functools
import math
import re
from collections import Counter, defaultdict
from collections.abc import Iterable

from .duplicates import FUZZY, GENERIC, latin, sounds, words

ENOUGH = 0.8     # how much of the two names has to agree, by the weight of their words
APART = 0.1      # how much better the best name has to fit than the next one
MOST = 300       # names that are compared with one name. With more it is left open
MOST_WORDS = 20  # a longer text is no name, and only the very same one counts. So it is with longer words:
LONGEST = 40     # comparing two takes time that grows with the square of their length
_PRIVATE = re.compile(r"\(\s*p\s*\)|\bp\.?\s+(?=ltd|limited)", re.IGNORECASE)  # (P) Ltd.
KNOWN = 0.05     # a trade word such as Traders counts as if at least this share of all names had it


@functools.lru_cache(maxsize=100_000)
def _same(a: str, b: str) -> float:
    """How far two words are the same one, 0 to 1."""
    if a == b:
        return 1.0
    if len(a) > LONGEST or len(b) > LONGEST or any(c.isdigit() for c in a + b):
        return 0.0
    short, long = sorted((a, b), key=len)
    if long in GENERIC and len(short) >= 3 and short[:3] == long[:3]:  # Of other words that says nothing: Ram is not Ramesh
        letters = iter(long)
        if (short in GENERIC and short[:4] == long[:4]) or all(c in letters for c in short):
            return 0.9  # Trading for Traders, Ent and Entps for Enterprises
    if len(short) < 3:
        return 0.0
    alike = difflib.SequenceMatcher(None, a, b, autojunk=False).ratio()
    if sounds(a) == sounds(b) and alike >= (0.7 if a in GENERIC or b in GENERIC else 0.8):
        return 0.95
    return alike if len(short) >= 4 and alike >= FUZZY else 0.0


class Names:
    """The names of one list. Built once, then asked for one name after the other."""

    def __init__(self, names: Iterable[str]):
        self.of: dict[tuple[str, ...], list[str]] = defaultdict(list)  # the words of a name -> how it is written
        self.turned: dict[tuple[str, ...], list[tuple[str, ...]]] = defaultdict(list)  # Rao Suresh for Suresh Rao
        for n in dict.fromkeys(names):
            if w := self._words(n):
                self.of[w].append(n)
        for w in self.of:
            self.turned[tuple(sorted(w))].append(w)
        self.count: Counter[str] = Counter(x for w in self.of for x in set(w))
        self.holding: dict[str, set[tuple[str, ...]]] = defaultdict(set)  # a word -> the names with it
        for w in self.of:
            if len(w) <= MOST_WORDS:
                for x in w:
                    self.holding[x].add(w)
        self.written: dict[str, list[str]] = defaultdict(list)  # a key -> the words that have it
        for x in self.holding:
            for k in self._keys(x):
                self.written[k].append(x)
        self.known: dict[str, set[tuple[str, ...]]] = {}

    @staticmethod
    def _words(name: str) -> tuple[str, ...]:
        return tuple(words(latin(_PRIVATE.sub(" ", name))))

    @staticmethod
    def _keys(x: str) -> set[str]:
        """Two words that count as the same share one of these: how they begin, how they sound, or all letters but one."""
        if len(x) > LONGEST:
            return {x}
        out = {x[:3]} | ({f"~{s}"} if len(s := sounds(x)) >= 2 else set())
        return out | {f"-{x[:i]}{x[i + 1:]}" for i in range(len(x))} | {f"-{x}"} if len(x) >= 4 else out

    def _weight(self, word: str) -> float:
        share = (self.count[word] + 1) / (len(self.of) + 20)
        return math.log2(1 / min(max(share, KNOWN if word in GENERIC else 0.0), 0.5))

    def _score(self, a: tuple[str, ...], b: tuple[str, ...]) -> float:
        """How alike two names are, 0 to 1. Rare words count for more."""
        left, over, both, all_ = list(b), [], 0.0, 0.0
        for x in sorted(a, key=self._weight, reverse=True):
            best = max(left, key=lambda y: _same(x, y), default=None)
            if best is None or not (s := _same(x, best)):
                over.append(x)
                continue
            left.remove(best)
            weight = min(self._weight(x), self._weight(best))
            both, all_ = both + s * weight, all_ + weight
        if over and left or not all(x in GENERIC for x in (*over, *left)):
            return 0.0
        return both / (all_ + sum(self._weight(x) for x in (*over, *left)) / 2)

    def _with(self, x: str) -> set[tuple[str, ...]]:
        """The names with a word like this one."""
        if x not in self.known:
            alike = {y for k in self._keys(x) for y in self.written.get(k, ())}
            self.known[x] = set().union(*(self.holding[y] for y in alike if _same(x, y)))
        return self.known[x]

    def _near(self, w: tuple[str, ...]) -> set[tuple[str, ...]] | None:
        """Every name that could stand for this one, or None if those are too many to look at. A part of them would not do:
        the one that is left out could fit just as well."""
        if len(w) > MOST_WORDS:
            return set()
        own = sorted((self._with(x) for x in {x for x in w if x not in GENERIC}), key=len)
        if not own:
            out = set().union(*map(self._with, set(w)))
        else:  # each of these words needs its like
            out = own[0]
            for more in own[1:]:
                if len(out) <= MOST:
                    break
                out = out & more
        return out if len(out) <= MOST else None

    def find(self, name: str) -> tuple[list[str], bool]:
        """How the name it stands for is written in the list, or nothing. And whether it was left open, because more
        than one fits or too many could."""
        if not (w := self._words(name)):
            return [], False
        if w in self.of:
            return self.of[w], False
        if turned := self.turned.get(tuple(sorted(w))):
            return (self.of[turned[0]], False) if len(turned) == 1 else ([], True)
        if (near := self._near(w)) is None:
            return [], True
        fits = sorted(((s, x) for x in near if (s := self._score(w, x)) >= ENOUGH - APART), reverse=True)
        if not fits or fits[0][0] < ENOUGH:
            return [], False
        if len(fits) > 1 and fits[0][0] - fits[1][0] < APART:
            return [], True
        return self.of[fits[0][1]], False

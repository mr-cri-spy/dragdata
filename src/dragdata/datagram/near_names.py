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
from collections.abc import Iterable, Iterator

from .duplicates import FUZZY, GENERIC, latin, sounds, words

ENOUGH = 0.8     # how much of the two names has to agree, by the weight of their words
APART = 0.1      # how much better the best name has to fit than the next one
MOST = 300       # names that are compared with one name. With more it is left open
MOST_WORDS = 20  # a longer text is no name, and only the very same one counts. So it is with longer words:
LONGEST = 40     # comparing two takes time that grows with the square of their length
_PRIVATE = re.compile(r"\(\s*p\s*\)|\bp\.?\s+(?=ltd|limited)", re.IGNORECASE)  # (P) Ltd.
KEPT = 200_000   # so many names are remembered at once for the words that were asked for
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


def _pairs(x: str) -> frozenset[tuple[str, int]]:
    """The pairs of letters next to each other, with a number for one that comes again."""
    seen: Counter[str] = Counter()
    out = set()
    for i in range(len(x) - 1):
        seen[p := x[i:i + 2]] += 1
        out.add((p, seen[p]))
    return frozenset(out)


@functools.lru_cache(maxsize=None)  # at most LONGEST
def _lengths(a: int) -> list[tuple[int, int, int, int]]:
    """How long a word can be that is as alike to one of ``a`` letters as ``FUZZY`` asks. For each length ``b``: how many letters of
    either word the other may lack, and how many pairs of letters both then have at least. A letter that only one of them has
    takes away at most two pairs of that word and one of the other."""
    out = []
    for b in range(4, LONGEST + 1):
        both = next(m for m in range(a + b + 1) if 2 * m / (a + b) >= FUZZY)
        if min(a, b) >= max(both, 4):
            out.append((b, a - both, b - both, max(3 * both - 1 - a - b, 1)))
    return out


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
        self.begins: dict[str, list[str]] = defaultdict(list)  # three letters -> the words that begin so
        self.said: dict[str, list[str]] = defaultdict(list)  # how words sound -> those that do
        self.pairs: dict[str, frozenset[tuple[str, int]]] = {}
        self.paired: dict[tuple[str, int, int], list[str]] = defaultdict(list)  # a pair, how long a word is, and where in it -> the words
        for x in self.holding:
            if 3 <= len(x) <= LONGEST and not any(c.isdigit() for c in x):
                self.begins[x[:3]].append(x)
                self.said[sounds(x)].append(x)
                self.pairs[x] = _pairs(x)
                for i in range(len(x) - 1):
                    self.paired[x[i:i + 2], len(x), i].append(x)
        self.known: dict[str, set[tuple[str, ...]]] = {}
        self.room = KEPT

    @staticmethod
    def _words(name: str) -> tuple[str, ...]:
        return tuple(words(latin(_PRIVATE.sub(" ", name))))

    def _like(self, x: str) -> set[str]:
        """Every word of the list that counts as the same as this one. None may be missing: a name that is left out could fit
        just as well as the one that is found. So this follows the three ways in which ``_same`` takes two words for one."""
        maybe = {x} if x in self.holding else set()
        if 3 <= len(x) <= LONGEST and not any(c.isdigit() for c in x):
            maybe.update(y for y in self.begins.get(x[:3], ()) if x in GENERIC or y in GENERIC)
            maybe.update(self.said.get(sounds(x), ()))
            maybe.update(self._spelled(x))
        return {y for y in maybe if _same(x, y)}

    def _spelled(self, x: str) -> Iterator[str]:
        """The words that share enough pairs of letters with this one."""
        mine = _pairs(x)
        for n, lost, new, need in _lengths(len(x)):
            at = [[p for j in range(max(i - lost, 0), i + new + 1) if (p := self.paired.get((x[i:i + 2], n, j)))] for i in range(len(x) - 1)]
            at.sort(key=lambda found: sum(map(len, found)))
            # whoever shares ``need`` of the pairs has one of any len(at) - need + 1 of them, so the rarest will do
            for y in {y for found in at[:len(at) - need + 1] for part in found for y in part}:
                if len(mine & self.pairs[y]) >= need:
                    yield y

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
        if (out := self.known.get(x)) is None:
            alike = self._like(x)
            if len(alike) == 1:
                return self.holding[next(iter(alike))]
            out = set().union(*(self.holding[y] for y in alike))
            if len(out) <= self.room:  # a common first name can stand in thousands of names, so not all of them are kept
                self.room -= len(out)
                self.known[x] = out
        return out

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
        if len(w) <= MOST_WORDS and (turned := self.turned.get(tuple(sorted(w)))):
            return (self.of[turned[0]], False) if len(turned) == 1 else ([], True)
        if (near := self._near(w)) is None:
            return [], True
        fits = sorted(((s, x) for x in near if (s := self._score(w, x)) >= ENOUGH - APART), reverse=True)
        if not fits or fits[0][0] < ENOUGH:
            return [], False
        if len(fits) > 1 and fits[0][0] - fits[1][0] < APART:
            return [], True
        return self.of[fits[0][1]], False

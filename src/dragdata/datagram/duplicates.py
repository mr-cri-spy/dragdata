"""Which records of one type probably describe the same thing, and why.

A Fellegi-Sunter model in plain Python: each piece of evidence adds or removes bits, and rare
agreement counts for more than common agreement. Sharing a phone number says a lot; sharing
"Pune" or the word "Traders" says little. The reasons are returned with the score, so a reviewer
sees why a pair was suggested. Nothing here merges anything.

``scripts/measure_duplicates.py`` measures it against labelled pairs. See docs/DATAGRAM_DUPLICATES.md
before changing a constant.
"""
from __future__ import annotations

import difflib
import functools
import math
import re
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

THRESHOLD = 0.5       # suggest a pair when it is more likely than not the same thing
PRIOR = 0.1           # expected duplicates per record, before looking at any evidence
SMOOTH = 200          # stands in for the records a small workspace does not have yet
MAX_BLOCK = 60        # a value shared by more records than this is no reason to compare them. Pairing up two
                      # such values was tried: recall rose by 0.6 points and precision fell by 10
AGREE, DISAGREE = 0.8, 0.3  # how often true duplicates agree on a property, and how often they differ
DISAGREE_UNIQUE = 0.1  # the same for a property that is nearly unique, such as a tax number or a phone
FUZZY = 0.82          # two words or values this similar may be spellings of each other

# Legal forms and honorifics carry no identity. Generic trade words carry little, even in a workspace
# too small to show that they are common.
NOISE = frozenset("inc ltd llc llp corp corporation co company limited plc pvt private the and of mr mrs ms dr m s gmbh sa".split())
GENERIC = frozenset("traders trading enterprises enterprise industries industry agencies agency stores store services service "
                    "solutions systems group international foods textiles motors electronics steel hardware medical "
                    "pharma logistics retail builders restaurant cafe hotel global india associates sons brothers".split())


def plain(value: Any) -> str:
    text = unicodedata.normalize("NFKD", str(value).casefold())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"[\W_]+", " ", text).strip()


def words(title: str) -> list[str]:
    all_words = plain(title.replace("'", "")).split()
    return [w for w in all_words if w not in NOISE] or all_words


def _ratio(a: str, b: str) -> float:
    """Share of letters in common, or 0 below FUZZY. The two cheap upper bounds skip most of the work."""
    m = difflib.SequenceMatcher(None, a, b, autojunk=False)
    if m.real_quick_ratio() < FUZZY or m.quick_ratio() < FUZZY:
        return 0.0
    return r if (r := m.ratio()) >= FUZZY else 0.0


@functools.lru_cache(maxsize=200_000)
def alike(a: str, b: str) -> float:
    """0 to 1. An abbreviation such as "intl" or "ent" is not a typing error and scores by its first letters."""
    if a == b:
        return 1.0
    short, long = sorted((a, b), key=len)
    if len(short) >= 3 and long.startswith(short):
        return 0.9
    if len(short) < 4 or abs(len(a) - len(b)) > 3 or a.isdigit() or b.isdigit():
        return 0.0
    return _ratio(a, b)


def comparable(value: Any) -> str | None:
    """The value in a form that can be compared, or None when equality would say nothing about identity."""
    if value is None or isinstance(value, (bool, float, dict, list)):
        return None  # amounts and flags describe a thing; they do not identify it
    text = plain(value)
    digits = re.sub(r"\D", "", text)
    if digits and len(digits) >= 0.7 * len(text.replace(" ", "")):
        return digits[-10:] if len(digits) >= 4 else None  # phone numbers with and without a country code
    return text if len(text) >= 2 else None


@dataclass(slots=True)
class Record:
    id: str
    title: str
    properties: dict[str, Any]
    words: list[str] = field(default_factory=list)
    values: dict[str, str] = field(default_factory=dict)


@dataclass(slots=True)
class Match:
    a: str
    b: str
    probability: float
    bits: float
    reasons: list[str]


class Matcher:
    """Compares the records of one object type. Build it once, then ask for pairs."""

    def __init__(self, records: Iterable[tuple[str, str, dict[str, Any]]], ignore: Iterable[str] = ()):
        skip = set(ignore)
        self.records: dict[str, Record] = {}
        self.word_count: Counter[str] = Counter()
        self.name_count: Counter[str] = Counter()
        self.value_count: dict[str, Counter[str]] = defaultdict(Counter)
        blocks: dict[tuple[str, str], list[str]] = defaultdict(list)
        for rid, title, props in records:
            r = Record(rid, title, props, words(title))
            r.values = {k: v for k, raw in props.items() if k not in skip and raw != title
                        and (v := comparable(raw)) is not None}
            self.records[rid] = r
            self.word_count.update(set(r.words))
            self.name_count[" ".join(r.words)] += 1
            for w in {x[:4] for x in r.words}:
                blocks["", w].append(rid)
            for k, v in r.values.items():
                self.value_count[k][v] += 1
                blocks[k, v].append(rid)
        self.blocks = [ids for ids in blocks.values() if 1 < len(ids) <= MAX_BLOCK]
        # Differing on a two-value property such as Retail or Wholesale says less than on a phone number.
        self.differ: dict[str, float] = {}
        self.unique: set[str] = set()
        for k, counts in self.value_count.items():
            total = sum(counts.values())
            chance = sum((n / total) ** 2 for n in counts.values())
            if len(counts) > 0.8 * total:
                self.unique.add(k)
            usual = DISAGREE_UNIQUE if k in self.unique else DISAGREE
            self.differ[k] = min(0.0, math.log2(usual / max(1 - chance, usual)))
        self.size = len(self.records)
        self.prior = math.log2(PRIOR / (self.size + SMOOTH))

    def _rarity(self, count: int, floor: float = 0.0) -> float:
        """How often two unrelated records would share this by chance."""
        return max((count + 1) / (self.size + SMOOTH), floor)

    def _word_bits(self, w: str) -> float:
        return math.log2(1 / self._rarity(self.word_count[w], 0.05 if w in GENERIC else 0.0))

    def _title(self, a: Record, b: Record) -> tuple[float, str]:
        left, bits, hits = list(b.words), 0.0, 0
        for w in a.words:
            best = max(left, key=lambda x: alike(w, x), default=None)
            s = alike(w, best) if best is not None else 0.0
            if best is not None and s:
                left.remove(best)
                hits += 1
                bits += AGREE * s * min(self._word_bits(w), self._word_bits(best))
            else:
                bits -= 0.5 * self._word_bits(w)
        bits -= 0.5 * sum(self._word_bits(w) for w in left)
        if a.words == b.words:
            return bits, "Same name"
        return bits, f"{hits} of {max(len(a.words), len(b.words))} name words match"

    def compare(self, a: Record, b: Record, floor: float = -math.inf) -> Match | None:
        """The evidence for one pair, or None once it cannot reach ``floor`` bits."""
        bits, first = self._title(a, b)
        bits += self.prior
        same_name = a.words == b.words
        agree: list[str] = []
        unsure: list[tuple[str, float]] = []
        for k in a.values.keys() & b.values.keys():
            x, y = a.values[k], b.values[k]
            weight = max(0.0, math.log2(AGREE / self._rarity(max(self.value_count[k][x], self.value_count[k][y]))))
            if x == y:
                bits += weight
                agree.append(f"Same {k}")
            else:
                unsure.append((k, weight / 2))
        if bits + sum(w for _, w in unsure) < floor and not same_name:
            return None
        against: list[str] = []
        clash = False
        for k, half in unsure:
            if _similar(a.values[k], b.values[k]):
                bits += half
                agree.append(f"Similar {k}")
            else:
                bits += self.differ[k]
                clash = clash or k in self.unique
                against.append(f"Different {k}")
        if same_name and not clash and self.name_count[" ".join(a.words)] <= 3:
            bits = max(bits, 0.0)  # a rare name twice, and no number that says otherwise: worth asking
        bits = max(-60.0, min(60.0, bits))
        one, two = sorted((a.id, b.id))
        return Match(one, two, 2 ** bits / (1 + 2 ** bits), bits, [first, *sorted(agree), *sorted(against)])

    def candidates(self, ids: Iterable[str]) -> set[tuple[str, str]]:
        wanted = set(ids) & self.records.keys()
        out = set()
        for members in self.blocks:
            for x in wanted.intersection(members):
                out.update((min(x, y), max(x, y)) for y in members if y != x)
        return out

    def matches(self, ids: Iterable[str] | None = None, threshold: float = THRESHOLD) -> list[Match]:
        pairs = self.candidates(self.records if ids is None else ids)
        floor = math.log2(threshold / (1 - threshold))
        found = (self.compare(self.records[a], self.records[b], floor) for a, b in pairs)
        return sorted((m for m in found if m is not None and m.probability >= threshold), key=lambda m: (-m.bits, m.a, m.b))


@functools.lru_cache(maxsize=200_000)
def _similar(x: str, y: str) -> bool:
    if x.isdigit() and y.isdigit():
        if len(x) != len(y) or len(x) < 6:
            return False
        off = [i for i in range(len(x)) if x[i] != y[i]]  # one wrong digit, or two neighbours swapped
        return len(off) == 1 or (len(off) == 2 and off[1] == off[0] + 1 and x[off[0]] == y[off[1]] and x[off[1]] == y[off[0]])
    shorter, longer = sorted((x.split(), y.split()), key=len)
    if len(shorter) >= 2 and all(any(alike(p, q) for q in longer) for p in shorter):
        return True  # an address with extra or reordered parts
    return min(len(x), len(y)) >= 5 and _ratio(x, y) > 0

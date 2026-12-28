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
LARGE = 20_000        # in a longer list so many share a value that pairs which share nothing rarer are compared as well,
MAX_TWICE = 10        # if at most this many records share the same two of those values,
SURER = 1.0           # and suggested with this many bits more, as most of what this adds is a coincidence. Measured, see the page
AGREE, DISAGREE = 0.8, 0.3  # how often true duplicates agree on a property, and how often they differ
DISAGREE_UNIQUE = 0.1  # the same for a property that is nearly unique, such as a tax number or a phone
FUZZY = 0.82          # two words or values this similar may be spellings of each other

# Legal forms and honorifics carry no identity. Generic trade words carry little, even in a workspace
# too small to show that they are common.
NOISE = frozenset("inc ltd llc llp corp corporation co company limited plc pvt private the and of mr mrs ms dr m s gmbh sa".split())
GENERIC = frozenset("traders trading enterprises enterprise industries industry agencies agency stores store services service "
                    "solutions systems group international foods textiles motors electronics steel hardware medical "
                    "pharma logistics retail builders restaurant cafe hotel global india associates sons brothers".split())


# Every script of India names its letters alike in Unicode: DEVANAGARI LETTER KA, TELUGU LETTER KA. So one short table reads
# them all, roughly as people write names in Latin letters. It is for comparing only and never shown.
INDIC = frozenset("DEVANAGARI BENGALI GURMUKHI GUJARATI ORIYA TAMIL TELUGU KANNADA MALAYALAM".split())
SILENT_END = frozenset("DEVANAGARI BENGALI GURMUKHI GUJARATI".split())  # a last "a" that is not written is not said either
_VOWEL = {"A": "a", "AA": "a", "I": "i", "II": "i", "U": "u", "UU": "u", "E": "e", "EE": "e", "AI": "ai", "O": "o", "OO": "o", "AU": "au",
          "VOCALIC R": "ri", "CANDRA E": "e", "CANDRA O": "o", "SHORT E": "e", "SHORT O": "o"}
_CONSONANT = {"c": "ch", "ch": "ch", "tt": "t", "tth": "th", "dd": "d", "ddh": "dh", "nn": "n", "nnn": "n", "ss": "sh", "ll": "l", "lll": "l",
              "rr": "r", "rrr": "r", "ddd": "r", "dddh": "rh", "ny": "n", "khh": "kh", "ghh": "g", "yy": "y"}
_SIGN = {"ANUSVARA": "n", "CANDRABINDU": "n", "VISARGA": "h"}


@functools.lru_cache(maxsize=2_000)
def _letter(c: str) -> tuple[str, str, str] | None:
    """The script of one Indian letter, what kind it is and how it reads."""
    script, _, rest = unicodedata.name(c, "").partition(" ")
    if script not in INDIC:
        return None
    what, _, name = rest.partition(" ")
    if rest.startswith("VOWEL SIGN "):
        return script, "sign", _VOWEL.get(rest[11:], "")
    if what == "DIGIT":
        return script, "other", str(unicodedata.digit(c, ""))
    if what == "SIGN":
        return script, "stop" if name == "VIRAMA" else "mark", _SIGN.get(name, "")
    if what == "LETTER" and name in _VOWEL:
        return script, "other", _VOWEL[name]
    if what == "LETTER" and name.startswith("CHILLU "):
        return script, "other", _CONSONANT.get(name[7:].lower(), name[7:].lower())
    if what == "LETTER" and name.endswith("A") and name.isalpha():
        return script, "consonant", _CONSONANT.get(name[:-1].lower(), name[:-1].lower())
    return script, "mark", {"TIPPI": "n", "BINDI": "n"}.get(rest, "")


def latin(text: str) -> str:
    """Indian letters as Latin ones, and everything else as it is."""
    if text.isascii():
        return text
    out: list[str] = []
    said = ""  # the script of a consonant whose "a" is not written
    for c in text:
        found = _letter(c)
        if found is None:
            if said and (c.isalnum() or said not in SILENT_END):
                out.append("a")
            out.append(c)
            said = ""
            continue
        script, kind, reads = found
        if said and kind in ("consonant", "other") or said and kind == "mark" and reads:
            out.append("a")
        if kind != "mark" or reads:
            said = script if kind == "consonant" else ""
        out.append(reads)
    if said and said not in SILENT_END:
        out.append("a")
    return "".join(out)


def plain(value: Any) -> str:
    text = unicodedata.normalize("NFKD", latin(unicodedata.normalize("NFC", str(value))).casefold())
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


@functools.lru_cache(maxsize=50_000)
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


_SOUNDS = [(re.compile(p), r) for p, r in (("ph", "f"), ("sh", "s"), ("ch", "c"), ("([tdbkgj])h", r"\1"), ("w", "v"), ("ck|q|c(?![eiy])", "k"),
                                           ("z", "j"), ("x", "ks"), ("(?<=.)[aeiouy]", ""), (r"(.)\1+", r"\1"))]


@functools.lru_cache(maxsize=50_000)
def sounds(word: str) -> str:
    """The consonants of a word, however they are spelled: "kohinur" and "kohinoor" are both "khnr"."""
    for p, r in _SOUNDS:
        word = p.sub(r, word)
    return word


def across(a: str, b: str) -> float:
    """``alike`` for a word that was written in an Indian script and one that was not. The vowels say little then."""
    if (s := alike(a, b)) or sounds(a) != sounds(b):
        return s
    return 0.9 if len(sounds(a)) >= 3 or difflib.SequenceMatcher(None, a, b, autojunk=False).ratio() >= 0.75 else 0.0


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
    indian: bool  # the name is written in an Indian script
    words: list[str] = field(default_factory=list)
    values: dict[str, str] = field(default_factory=dict)


@dataclass(slots=True)
class Match:
    a: str
    b: str
    probability: float
    bits: float
    reasons: list[str]
    signs: list[str]  # the same evidence for ``fit``: "name:same" or "name:part", then "same:", "similar:" and "different:" with a property


@dataclass(frozen=True, slots=True)
class Tuning:
    """What the owners of a workspace know about one type, see ``matching``."""
    sure: float = THRESHOLD
    ignore: frozenset[str] = frozenset()    # says nothing about whether two records are the same thing
    identify: frozenset[str] = frozenset()  # two records in which this clearly differs are two things
    learned: dict[str, float] = field(default_factory=dict)  # what people's decisions add to a sign, from ``fit``


USUAL = Tuning()
ANY = "any"        # a sign that every pair has
MOST_SURE = 4.0    # evidence beyond this counts no further once decisions are weighed in, so that they can speak against it
HOLD = 1.0         # how strongly a sign stays at 0 until several decisions say otherwise


def _chance(odds: float) -> float:
    return 1 / (1 + math.exp(-max(-60.0, min(60.0, odds))))


def weigh(bits: float, signs: Iterable[str], learned: dict[str, float]) -> float:
    """The log odds (natural) of a pair with what was learned added."""
    return max(-MOST_SURE, min(MOST_SURE, bits * math.log(2))) + learned.get(ANY, 0.0) + sum(learned.get(s, 0.0) for s in signs)


def fit(decided: list[tuple[float, list[str], bool]]) -> dict[str, float]:
    """What each sign is worth beyond what the model gives it, from pairs that people called the same thing or not.

    Logistic regression with the model's own evidence as the start and a pull towards 0, one sign at a time until nothing
    moves. A sign seen once is left out: it would only repeat that one decision."""
    seen: dict[str, list[int]] = defaultdict(list)
    for i, (_, signs, _same) in enumerate(decided):
        for s in {ANY, *signs}:
            seen[s].append(i)
    odds = [weigh(bits, (), {}) for bits, _, _ in decided]
    learned = {s: 0.0 for s, at in sorted(seen.items()) if len(at) > 1}
    for _ in range(100):
        moved = 0.0
        for s, was in learned.items():
            slope, bend = -HOLD * was, HOLD
            for i in seen[s]:
                p = _chance(odds[i])
                slope += decided[i][2] - p
                bend += p * (1 - p)
            step = max(-1.0, min(1.0, slope / bend))
            learned[s] = was + step
            for i in seen[s]:
                odds[i] += step
            moved = max(moved, abs(step))
        if moved < 0.001:
            break
    return {s: round(w, 3) for s, w in learned.items() if abs(w) >= 0.05}


def _twice(common: dict[tuple[str, str], list[str]]) -> list[list[str]]:
    """Records that share the same two common values, such as a name word and a pincode."""
    has: dict[str, list[int]] = defaultdict(list)
    for i, ids in enumerate(common.values()):
        for rid in ids:
            has[rid].append(i)
    out = []
    for i, ids in enumerate(common.values()):  # one value at a time, as all pairs of values together would take a lot of memory
        shared: dict[int, list[str]] = defaultdict(list)
        for rid in ids:
            for other in has[rid]:
                if other > i:
                    shared[other].append(rid)
        out += [both for both in shared.values() if 1 < len(both) <= MAX_TWICE]
    return out


class Matcher:
    """Compares the records of one object type. Build it once, then ask for pairs."""

    def __init__(self, records: Iterable[tuple[str, str, dict[str, Any]]], ignore: Iterable[str] = (), tuning: Tuning = USUAL):
        self.tuning = tuning
        skip = {*ignore, *tuning.ignore}
        self.records: dict[str, Record] = {}
        self.word_count: Counter[str] = Counter()
        self.name_count: Counter[str] = Counter()
        self.value_count: dict[str, Counter[str]] = defaultdict(Counter)
        for rid, title, props in records:  # one at a time, so that a long list need not be in memory as it was stored
            self.records[rid] = Record(rid, latin(title) != title, words(title), {
                k: v for k, raw in props.items() if k not in skip and raw != title and (v := comparable(raw)) is not None})
        starts: Counter[str] = Counter()
        mixed = len({r.indian for r in self.records.values()}) > 1
        for rid, r in self.records.items():
            self.word_count.update(set(r.words))
            self.name_count[" ".join(r.words)] += 1
            starts.update({x[:4] for x in r.words})
            for k, v in r.values.items():
                self.value_count[k][v] += 1
        blocks: dict[tuple[str, str], list[str]] = defaultdict(list)
        for rid, r in self.records.items():  # most values are there once, and need no block
            for w in {x[:4] for x in r.words}:
                if starts[w] > 1:
                    blocks["", w].append(rid)
            for w in {sounds(x) for x in r.words} if mixed else ():
                blocks["~", w].append(rid)
            for k, v in r.values.items():
                if self.value_count[k][v] > 1:
                    blocks[k, v].append(rid)
        self.blocks = [ids for ids in blocks.values() if 1 < len(ids) <= MAX_BLOCK]
        self.twice = _twice({k: ids for k, ids in blocks.items() if len(ids) > MAX_BLOCK and k[0] != "~"}) if len(self.records) > LARGE else []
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

    def _title(self, a: Record, b: Record) -> tuple[float, str, bool]:
        """The evidence of the names, in words, and whether it is the same name."""
        left, bits, hits = list(b.words), 0.0, 0
        same = across if a.indian != b.indian else alike
        for w in a.words:
            best = max(left, key=lambda x: same(w, x), default=None)
            s = same(w, best) if best is not None else 0.0
            if best is not None and s:
                left.remove(best)
                hits += 1
                bits += AGREE * s * min(self._word_bits(w), self._word_bits(best))
            else:
                bits -= 0.5 * self._word_bits(w)
        bits -= 0.5 * sum(self._word_bits(w) for w in left)
        if a.words == b.words:
            return bits, "Same name", True
        if a.indian != b.indian and hits == len(a.words) == len(b.words):
            return bits, "Same name in another script", True
        return bits, f"{hits} of {max(len(a.words), len(b.words))} name words match", False

    def compare(self, a: Record, b: Record, floor: float = -math.inf) -> Match | None:
        """The evidence for one pair, or None once it cannot reach ``floor`` bits."""
        bits, first, same_name = self._title(a, b)
        bits += self.prior
        agree: list[str] = []
        signs = ["name:same" if same_name else "name:part"]
        unsure: list[tuple[str, float]] = []
        for k in a.values.keys() & b.values.keys():
            x, y = a.values[k], b.values[k]
            weight = max(0.0, math.log2(AGREE / self._rarity(max(self.value_count[k][x], self.value_count[k][y]))))
            if x == y:
                bits += weight
                agree.append(f"Same {k}")
                signs.append(f"same:{k}")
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
                signs.append(f"similar:{k}")
            else:
                if k in self.tuning.identify:
                    return None
                bits += self.differ[k]
                signs.append(f"different:{k}")
                clash = clash or k in self.unique
                against.append(f"Different {k}")
        if same_name and not clash and max(self.name_count[" ".join(x.words)] for x in (a, b)) <= 3:
            bits = max(bits, 0.0)  # a rare name twice, and no number that says otherwise: worth asking
        bits = max(-60.0, min(60.0, bits))
        one, two = sorted((a.id, b.id))
        probability, reasons = 2 ** bits / (1 + 2 ** bits), [first, *sorted(agree), *sorted(against)]
        # People only decide about pairs that were suggested, so what they say can take one away and never adds one.
        if self.tuning.learned and probability >= self.tuning.sure:
            probability = _chance(weigh(bits, signs, self.tuning.learned))
            change = weigh(0.0, signs, self.tuning.learned)
            if abs(change) >= 0.7:
                reasons.append(f"Earlier decisions speak {'for' if change > 0 else 'against'} it")
        return Match(one, two, probability, bits, reasons, signs)

    def candidates(self, ids: Iterable[str], blocks: list[list[str]] | None = None) -> set[tuple[str, str]]:
        wanted = set(ids) & self.records.keys()
        out = set()
        for members in self.blocks if blocks is None else blocks:
            for x in wanted.intersection(members):
                out.update((min(x, y), max(x, y)) for y in members if y != x)
        return out

    def matches(self, ids: Iterable[str] | None = None, threshold: float | None = None) -> list[Match]:
        threshold = self.tuning.sure if threshold is None else threshold
        among = self.records if ids is None else ids
        floor = math.log2(threshold / (1 - threshold))
        pairs = self.candidates(among)
        found = [m for a, b in pairs if (m := self.compare(self.records[a], self.records[b], floor)) and m.probability >= threshold]
        for a, b in self.candidates(among, self.twice):
            if (a, b) not in pairs and (m := self.compare(self.records[a], self.records[b], floor + SURER)) and m.bits >= floor + SURER \
                    and m.probability >= threshold:
                found.append(m)
        return sorted(found, key=lambda m: (-m.bits, m.a, m.b))


@functools.lru_cache(maxsize=50_000)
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

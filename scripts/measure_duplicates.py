"""Measure duplicate suggestions against labelled pairs: precision, recall and F1.

    python scripts/measure_duplicates.py                   # synthetic Indian trade data, made here
    python scripts/measure_duplicates.py --public DIR      # plus public benchmarks saved in DIR
    python scripts/measure_duplicates.py --large 60000     # only one long ledger, with time and memory
    python scripts/measure_duplicates.py --join 1500       # only joining a ledger to a list of customers by nearly the same name

Two synthetic sets use different names and random seeds. Constants in ``duplicates.py`` may be
changed while looking at ``trade-dev`` only; ``trade-test`` and the public sets are for reporting.
The synthetic businesses are random combinations of common words. DIR may hold Febrl ``dataset1.csv`` to
``dataset3.csv`` (synthetic people) and ``fodors.csv``, ``zagats.csv`` and ``gold.csv``
(restaurants); docs/DATAGRAM_DUPLICATES.md says where they come from.
"""
from __future__ import annotations

import argparse
import csv
import difflib
import json
import random
import re
import time
from collections import defaultdict
from dataclasses import dataclass
from itertools import combinations
from pathlib import Path
from typing import Literal

from dragdata.datagram import small_python
from dragdata.datagram.duplicates import Matcher, Tuning
from dragdata.datagram.matching import Judging, judge_of, lesson, takes
from dragdata.datagram.near_names import Names

Pair = tuple[str, str]


@dataclass
class Labelled:
    name: str
    records: list[tuple[str, str, dict]]
    truth: set[Pair]


NAMES = {
    "dev": (["Asha", "Ganesh", "Lakshmi", "Bharat", "Sai", "Balaji", "Krishna", "Durga", "Annapurna", "Shree Ram", "Vinayak",
             "Mahavir", "Navrang", "Padma", "Surya", "Tirupati", "Jai Hind", "Kaveri", "Nandi", "Om Shakti"],
            ["Traders", "Steel", "Textiles", "Foods", "Electronics", "Medical Stores", "Enterprises", "Hardware"]),
    "test": (["Meenakshi", "Hanuman", "Saraswati", "Venkateshwara", "Chamundi", "Rajdhani", "Sagar", "Himalaya", "Godavari",
              "Akash", "Swastik", "Narmada", "Royal", "Kohinoor", "Amrit", "Deccan", "Malabar", "Vaishnavi", "Gokul", "Triveni"],
             ["Agencies", "Industries", "Motors", "Pharma", "Logistics", "Agro Products", "Paper Mart", "Plastics"])}
CITIES = [("Pune", "411"), ("Mumbai", "400"), ("Bengaluru", "560"), ("Chennai", "600"), ("Delhi", "110"),
          ("Hyderabad", "500"), ("Jaipur", "302"), ("Kochi", "682"), ("Surat", "395"), ("Indore", "452")]
OTHER_CITY = {"Bengaluru": "Bangalore", "Mumbai": "Bombay", "Chennai": "Madras", "Delhi": "New Delhi", "Kochi": "Cochin"}
STREETS = ["MG Road", "Station Road", "Gandhi Nagar", "Nehru Street", "Market Yard", "Industrial Area", "Temple Street"]
SHORT = {"Enterprises": "Ent", "Industries": "Inds", "Agencies": "Agency", "Traders": "Trading Co", "Electronics": "Elec",
         "Logistics": "Logistic", "Medical Stores": "Medicals", "Products": "Prod", "Hardware": "Hardwares"}
SPELL = [("ee", "i"), ("sh", "s"), ("v", "w"), ("a", "aa"), ("th", "t"), ("i", "ee"), ("u", "oo"), ("ksh", "x")]


def _typo(r: random.Random, s: str) -> str:
    i = r.randrange(1, max(2, len(s) - 1))
    return r.choice([s[:i] + s[i + 1:], s[:i] + s[i:i + 1] * 2 + s[i + 1:], s[:i - 1] + s[i:i + 1] + s[i - 1:i] + s[i + 1:]])


def _rename(r: random.Random, name: str) -> str:
    for _ in range(r.choice([1, 1, 2])):
        kind = r.randrange(6)
        if kind == 0:
            name = _typo(r, name)
        elif kind == 1:
            name = r.choice(["M/s ", "M/S. ", "The "]) + name
        elif kind == 2:
            name += r.choice([" Pvt Ltd", " Private Limited", " (P) Ltd.", " LLP"])
        elif kind == 3:
            for full, short in SHORT.items():
                name = name.replace(full, short)
        elif kind == 4:
            old, new = r.choice(SPELL)
            name = name.replace(old, new, 1)
        else:
            name = name.upper()
    return name


def trade(split: str, n: int = 1500, seed: int = 7, more: list[str] | None = None) -> Labelled:
    """Customers from two ledgers. Different businesses often share a name, a city or a phone exchange."""
    r = random.Random(f"{split}-{seed}")
    first, line = NAMES[split]
    first = first + (more or [])
    records: list[tuple[str, str, dict]] = []
    truth: set[Pair] = set()
    for i in range(n):
        city, pin = r.choice(CITIES)
        name = f"{r.choice(first)} {r.choice(line)}" if r.random() < 0.7 else f"{r.choice(first)} {r.choice(first)} {r.choice(line)}"
        gst = f"{r.randrange(1, 37):02d}{''.join(r.choices('ABCDEFGHIJKLMNOPQRSTUVWXYZ', k=5))}{r.randrange(1000, 9999)}{r.choice('ABCDEFGH')}1Z{r.randrange(10)}"
        props = {"city": city, "pincode": f"{pin}{r.randrange(1, 60):03d}", "phone": f"9{r.randrange(10**8, 10**9)}",
                 "address": f"{r.randrange(1, 400)} {r.choice(STREETS)}", "gstin": gst, "segment": r.choice(["Retail", "Wholesale"]),
                 "creditLimit": float(r.randrange(1, 50) * 1000)}
        props = {k: v for k, v in props.items() if r.random() > {"gstin": 0.5, "phone": 0.25, "address": 0.2}.get(k, 0.03)}
        records.append((f"a{i}", name, props))
        if r.random() < 0.15:
            copy = dict(props, creditLimit=float(r.randrange(1, 50) * 1000), segment=r.choice(["Retail", "Wholesale"]))
            for k in list(copy):
                if r.random() < {"gstin": 0.5, "phone": 0.35, "address": 0.35, "pincode": 0.2, "city": 0.1}.get(k, 0):
                    del copy[k]
            if "phone" in copy and r.random() < 0.5:
                copy["phone"] = r.choice(["+91 ", "0", "+91-"]) + copy["phone"][:5] + r.choice([" ", ""]) + copy["phone"][5:]
            if "phone" in copy and r.random() < 0.15:
                copy["phone"] = f"9{r.randrange(10**8, 10**9)}"
            if "city" in copy and r.random() < 0.3:
                copy["city"] = OTHER_CITY.get(copy["city"], copy["city"])
            if "address" in copy and r.random() < 0.5:
                copy["address"] = copy["address"].replace("Road", "Rd").replace("Street", "St") + r.choice(["", ", 1st Floor"])
            records.append((f"b{i}", _rename(r, name), copy))
            truth.add((f"a{i}", f"b{i}"))
    r.shuffle(records)
    return Labelled(f"trade-{split}", records, truth)


SYLLABLES = "ra ma sha na vi ku la ti ga pa su de ja ka ni ha mo bha dha sa ri tu ve lo ke".split()


def large(split: str, n: int) -> Labelled:
    """``trade`` with more businesses. A longer list also has more names, though not as many more, so further ones are made up."""
    r, more = random.Random(f"names-{split}"), set[str]()
    while len(more) < int(20 * (n / 1500) ** 0.6) - 20:
        more.add("".join(r.choices(SYLLABLES, k=r.choice([2, 3, 3, 4]))).capitalize())
    d = trade(split, n, more=sorted(more))
    return Labelled(f"large-{split}", d.records, d.truth)


def outlets(split: str, n: int = 500, seed: int = 11) -> Labelled:
    """A ledger where a shared phone misleads: a third of the businesses have two or three outlets with one phone and one
    accountant. An outlet is not a duplicate of another. The real duplicates are at the same address."""
    r = random.Random(f"outlets-{split}-{seed}")
    first, line = NAMES[split]
    records: list[tuple[str, str, dict]] = []
    truth: set[Pair] = set()
    for i in range(n):
        name, phone = f"{r.choice(first)} {r.choice(first)} {r.choice(line)}", f"9{r.randrange(10**8, 10**9)}"
        for k in range(r.choice([1, 1, 1, 1, 2, 3])):
            city, pin = r.choice(CITIES)
            props = {"city": city, "pincode": f"{pin}{r.randrange(1, 60):03d}", "phone": phone, "address": f"{r.randrange(1, 400)} {r.choice(STREETS)}"}
            records.append((f"a{i}-{k}", name, props))
            if r.random() < 0.15:
                copy = dict(props)
                if r.random() < 0.4:
                    del copy["phone"]
                if r.random() < 0.5:
                    copy["address"] = copy["address"].replace("Road", "Rd").replace("Street", "St") + r.choice(["", ", 1st Floor"])
                records.append((f"b{i}-{k}", _rename(r, name), copy))
                truth.add((f"a{i}-{k}", f"b{i}-{k}"))
    r.shuffle(records)
    return Labelled(f"outlets-{split}", records, truth)


def taught(d: Labelled, answers: int, seed: int = 3) -> list[dict]:
    """Answer some suggestions at random as a person would, learn from them, and grade both ways on the other pairs only."""
    found = Matcher(d.records).matches()
    asked = random.Random(seed).sample(found, min(answers, len(found)))
    done = {(m.a, m.b) for m in asked}
    learned = lesson([(m.bits, m.signs, (m.a, m.b) in d.truth) for m in asked], 0.5)
    after = Matcher(d.records, tuning=Tuning(learned=learned["weights"] if learned["helps"] else {})).matches()
    return [{"set": d.name, "answers": len(asked), "learned": learned["helps"], "method": how, **grade({(m.a, m.b) for m in ms} - done, d.truth - done)}
            for how, ms in (("before", found), ("after", after))]


# A model as an owner would write it: a logistic regression that was fitted elsewhere, to the pairs of the ``dev`` set that share
# something rare. {0} are its weights: for the names, the same phone and another one, the same house number and
# another one, the same pincode and another one, and how alike the tax numbers are.
MODEL = '''def same_business(name_1: text, name_2: text, phone_1: text | None, phone_2: text | None, address_1: text | None, address_2: text | None,
                  pincode_1: text | None, pincode_2: text | None, gstin_1: text | None, gstin_2: text | None) -> number:
    """How likely two entries are one business."""
    start, name, phone, other_phone, house, other_house, pin, other_pin, gstin = {0}
    x = start + name * likeness(name_1, name_2)
    if phone_1 is not None and phone_2 is not None:
        x += phone if phone_1.replace(" ", "")[-10:] == phone_2.replace(" ", "")[-10:] else other_phone
    if address_1 is not None and address_2 is not None:
        x += house if address_1.split()[0] == address_2.split()[0] else other_house
    if pincode_1 is not None and pincode_2 is not None:
        x += pin if pincode_1 == pincode_2 else other_pin
    if gstin_1 is not None and gstin_2 is not None:
        x += gstin * (likeness(gstin_1, gstin_2) - 0.8)
    return 1 / (1 + exp(-x))
'''
WEIGHTS = {"outlets": "[-1.94, 1.13, 1.44, -4.19, 4.85, -6.79, 2.68, -4.62, 0]", "large": "[-15.23, 16.12, 10.51, -0.01, 4.31, -9.23, 0.75, -10.9, 34.54]"}


def judged(d: Labelled, how: Literal["adds", "decides"] = "decides", code: str = "") -> set[Pair]:
    """The pairs that are suggested when a function judges them, as in ``matching``."""
    f = small_python.read(code or MODEL.format(WEIGHTS[d.name.split("-")[0]]), {})
    properties = {k: small_python.TEXT for k in ("name", "phone", "address", "gstin", "city", "pincode")}
    first, second = takes(f, properties, {})
    judge = judge_of(f, Judging(function=f.name, how=how, first=first, second=second), small_python.Meter(10**12), {})
    records = [(rid, title, {**props, "name": title}) for rid, title, props in d.records]
    return {(m.a, m.b) for m in Matcher(records, tuning=Tuning(judge=judge)).matches()}


def public(folder: Path) -> list[Labelled]:
    out = []
    for k in (1, 2, 3):
        path = folder / f"dataset{k}.csv"
        if path.exists():
            groups: dict[str, list[str]] = defaultdict(list)
            people = []
            for row in csv.DictReader(path.open(encoding="utf-8"), skipinitialspace=True):
                rid = row.pop("rec_id").strip()
                groups[rid.split("-")[1]].append(rid)
                name = f"{row.pop('given_name') or ''} {row.pop('surname') or ''}".strip()
                people.append((rid, name, {a: v.strip() for a, v in row.items() if v and v.strip()}))
            out.append(Labelled(f"febrl-{k}", people, {(min(p), max(p)) for g in groups.values() for p in combinations(g, 2)}))
    if (folder / "gold.csv").exists():
        places = [(p + row.pop("id"), row.pop("name"), row) for p, f in (("f", "fodors.csv"), ("z", "zagats.csv"))
                  for row in csv.DictReader((folder / f).open(encoding="utf-8"))]
        gold = {("f" + g["fodors_id"], "z" + g["zagats_id"]) for g in csv.DictReader((folder / "gold.csv").open(encoding="utf-8"))}
        out.append(Labelled("restaurants", places, gold))
    return out


def titles_only(records) -> set[Pair]:
    """What DataGram did before: the first three letters agree and the names are at least 86% alike."""
    def norm(s: str) -> str:
        s = re.sub(r"[^a-z0-9 ]+", " ", s.casefold())
        s = re.sub(r"\b(inc|ltd|llc|corp|corporation|co|limited|plc|pvt|the|mr|mrs|ms|dr)\b", " ", s)
        return re.sub(r"\s+", " ", s).strip()
    blocks = defaultdict(list)
    for rid, title, _ in records:
        t = norm(title)
        if len(t) >= 4:
            blocks[t[:3]].append((rid, t))
    return {(min(a, b), max(a, b)) for group in blocks.values() for (a, x), (b, y) in combinations(group, 2)
            if difflib.SequenceMatcher(None, x, y).ratio() >= 0.86}


def grade(found: set[Pair], truth: set[Pair]) -> dict:
    hit = len(found & truth)
    p, r = hit / len(found) if found else 0.0, hit / len(truth)
    return {"suggested": len(found), "right": hit, "precision": round(p, 3), "recall": round(r, 3),
            "f1": round(2 * p * r / (p + r), 3) if hit else 0.0}


def joined(split: str, n: int, seed: int = 5) -> dict:
    """Names in a ledger, each written in another way, and the list of customers. One in five is no customer."""
    r = random.Random(f"join-{split}-{seed}")
    names = sorted({title for rid, title, _ in large(split, n).records if rid[0] == "a"})
    r.shuffle(names)
    here = names[len(names) // 5:]
    listed, start = Names(here), time.perf_counter()
    known, right, wrong, open_ = set(here), 0, 0, 0
    for name in names:
        found, unsure = listed.find(_rename(r, name))
        open_ += unsure
        right += found == [name] and name in known
        wrong += bool(found) and found != [name]
    return {"set": f"join-{split}", "names": len(names), "customers": len(here), "right": right, "wrong": wrong, "left open": open_,
            "precision": round(right / (right + wrong), 3), "recall": round(right / len(here), 3), "seconds": round(time.perf_counter() - start, 1)}


def main(argv: list[str] | None = None) -> list[dict]:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--public", type=Path)
    parser.add_argument("--large", type=int, metavar="N", help="businesses in the long ledger")
    parser.add_argument("--join", type=int, metavar="N", help="businesses in the list that a ledger is joined to")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    if args.join:
        found_rows = [joined("dev", args.join), joined("test", args.join)]
        print("\n".join(json.dumps(x) for x in found_rows))
        return found_rows
    if args.large:
        import resource  # not on Windows
        long, start = large("test", args.large), time.perf_counter()
        before = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        found = {(m.a, m.b) for m in Matcher(long.records).matches()}
        row = {"set": long.name, "records": len(long.records), "true pairs": len(long.truth), **grade(found, long.truth),
               "seconds": round(time.perf_counter() - start, 1), "MB more": (resource.getrusage(resource.RUSAGE_SELF).ru_maxrss - before) // 1024}
        print(json.dumps(row))
        return [row]
    rows = []
    for d in [trade("dev"), trade("test"), *(public(args.public) if args.public else [])]:
        for method, run in (("titles only", lambda: titles_only(d.records)),
                            ("evidence", lambda: {(m.a, m.b) for m in Matcher(d.records).matches()})):
            start = time.perf_counter()
            found = run()
            rows.append({"set": d.name, "records": len(d.records), "true pairs": len(d.truth), "method": method,
                         **grade(found, d.truth), "seconds": round(time.perf_counter() - start, 1)})
    lessons = [row for d in (outlets("dev"), outlets("test"), trade("test")) for n in (20, 60, 100) for row in taught(d, n)]
    if args.json:
        rows += lessons
        print(json.dumps(rows, indent=1))
    else:
        print("| " + " | ".join(rows[0]) + " |\n|" + "---|" * len(rows[0]))
        for row in rows:
            print("| " + " | ".join(str(v) for v in row.values()) + " |")
        print("\nLearning from answers, graded on the other pairs:")
        for row in lessons:
            print(row)
    return rows


if __name__ == "__main__":
    main()

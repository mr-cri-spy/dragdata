"""Explainable schema and ontology discovery for one extracted table.

Rules, in order, with the reason recorded on every mapping:

1. Identifier columns are those named ``<thing> id/number/code/...``. The table's own key is the
   identifier whose concept matches the table name, else one that matches an existing object
   type, else the first unique, complete identifier. One that repeats in an earlier table with the
   same columns is only unique here by chance, so it is not the key unless it matches the table name.
2. Other identifier columns become links to the object type of their concept. If that type
   does not exist yet it is created and its objects start as stubs that later files enrich.
3. Columns prefixed with a linked concept (``account_name`` next to ``account_id``) describe
   the linked object, not the row's own object, and are mapped there.
4. Everything else is a property of the table's object type.

A voucher or reference number says nothing about what it numbers: a sale and a receipt can both be voucher 12. So it
identifies a record among those of its own register, whose name gives the type, see ``is_paper``. A column that only counts
the rows, such as S.No, is no identifier at all, see ``counts_rows``.

No step uses an LLM, so the same input always gives the same proposal.
"""
from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass, field

from .profiling import id_concept, is_id_like, norm_name, normalize_key, pascal, singular, table_concept, tokens
from .valid_time import date_columns

TITLE_HINTS = ("name", "fullname", "title", "companyname", "displayname", "label", "productname",
               "customername", "accountname", "description", "subject")
OWN_NAMES = ("name", "fullname", "displayname")
ENOUGH_NAMES = 20  # rows. In fewer, names without a space can be chance


@dataclass
class ColumnMapping:
    column: str
    kind: str  # key | property | link | linked_property | ignored
    concept: str
    property_name: str
    transform: str
    rationale: str
    evidence: dict = field(default_factory=dict)
    through: str | None = None  # for a linked property: the column that links to the record it is about


@dataclass
class TablePlan:
    concept: str
    type_name: str
    key_column: str | None
    title_column: str | None
    mappings: list[ColumnMapping]
    rationale: str
    linked_titles: dict[str, str] = field(default_factory=dict)  # concept -> column for its title
    period: tuple[str, str | None] | None = None  # the columns with a row's first and last day
    said: dict = field(default_factory=dict)  # what people had written down when this was planned
    links: dict[str, str] = field(default_factory=dict)  # column -> the link type that a person named it for
    kinds: dict[str, str] = field(default_factory=dict)  # column -> the kind that a person said its values are, if they look like another
    declared: dict[str, str] = field(default_factory=dict)  # the same for every column, to tell which values are not of it
    counted: set[str] = field(default_factory=set)  # columns that only count the rows, so they say nothing about them

    def link_concepts(self) -> list[str]:
        return sorted({m.concept for m in self.mappings if m.kind == "link"})


LONGEST = 80  # characters of a name that is kept as it is written


def property_name(column: str) -> str:
    """In words of Latin letters, or as it is written if it has none, as in Hindi. What stands in brackets does not decide that, but it
    stays in the name, as it can be all that tells (Debit) from (Credit)."""
    own = re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", column)
    if not re.search(r"[A-Za-z]", own) and any(unicodedata.category(ch)[0] == "L" for ch in own):
        name = "_".join("".join(ch if unicodedata.category(ch)[0] in "LMN" else " " for ch in unicodedata.normalize("NFC", column)).split())
        return name if len(name) <= LONGEST else f"{name[:LONGEST - 9]}_{hashlib.sha256(name.encode()).hexdigest()[:8]}"
    toks = tokens(column)
    if not toks:
        return norm_name(column) or "value"
    return toks[0] + "".join(t.capitalize() for t in toks[1:])


def _title_column(columns: list[str], concept: str, exclude: set[str]) -> str | None:
    norm = {c: norm_name(c) for c in columns if c not in exclude}
    prefixed = norm_name(concept) + "name"
    for c, n in norm.items():
        if n == prefixed:
            return c
    for hint in TITLE_HINTS:
        for c, n in norm.items():
            if n == hint:
                return c
    for c, n in norm.items():
        if n.endswith("name") and not is_id_like(c):
            return c
    return None


def _history_key(id_cols: list[str], unique: list[str], concept: str, existing: set[str], key: str | None,
                 start: str, rows: list[dict]) -> str | None:
    """The identifier of a table that has several dated rows for one object, or None for an ordinary table."""
    def repeats(c: str) -> bool:
        keys = [normalize_key(r.get(c)) for r in rows]
        pairs = {(k, str(r.get(start))) for k, r in zip(keys, rows)}
        return None not in keys and len(set(keys)) < len(rows) and len(pairs) >= 0.98 * len(rows)
    # Another identifier that happens to be unique in a short file does not count when it comes later.
    first_unique = min((id_cols.index(c) for c in unique), default=len(id_cols))
    able = [c for i, c in enumerate(id_cols) if (c == key or i < first_unique) and repeats(c)]
    return next((c for c in able if (id_concept(c) or concept) == concept), None) or \
        next((c for c in able if id_concept(c) in existing), None) or next(iter(able), None)


def _technical_name(columns: list[str], concept: str, profiles: dict[str, dict], rows: list[dict], never: set[str], known: str | None) -> str | None:
    """A column of names such as ``csv-import`` that tell the rows of a table without an ID apart. The names of people and companies do
    not: two can have the same one, and a longer list of them always holds some with a space. ``known`` identified the records so far, so
    it goes on doing so in a shorter table, or each of them would become a new record."""
    for c in columns:
        if norm_name(c) not in {"name", "slug", norm_name(concept) + "name"} or c in never:
            continue
        keys = [normalize_key(r.get(c)) for r in rows]
        if None in keys or len(set(keys)) < len(keys):
            continue
        if c == known or profiles[c]["type"] == "text" and len(rows) >= ENOUGH_NAMES and not any(" " in str(k) for k in keys):
            return c
    return None


PAPERS = {"vch", "voucher", "ref", "reference", "doc", "document", "entry"}
REGISTERS = {"register", "voucher", "vch", "entry"}  # what a file of numbered papers is called besides what they are
PARTS_OF = {"line", "item", "detail", "entry"}
MONTHS = {"month", "formonth", "salarymonth", "paymonth", "payperiod", "period", "taxperiod", "returnperiod"}
# What happens to somebody again and again. Leave, sales and payments name the person or the customer, and each of them only once by chance.
HAPPENINGS = {"leave", "absence", "advance", "payment", "receipt", "collection", "refund", "sale", "purchase", "order", "invoice", "bill",
              "expense", "claim", "visit", "call", "meeting", "booking", "appointment", "return", "complaint", "delivery", "dispatch",
              "shipment", "transaction", "timesheet", "interview", "training", "repair"}
SOMEBODY = {"customer", "cust", "client", "buyer", "debtor", "supplier", "vendor", "seller", "creditor", "party", "ledger", "company", "firm",
            "employee", "emp", "staff", "worker", "person", "name", "member", "patient", "student", "driver", "agent", "item", "product",
            "project", "vehicle", "machine", "asset"}
COUNTS = {"s", "sr", "sl", "sno", "srno", "slno"}  # they count the rows by their name alone
MAY_COUNT = {"sn", "serial", "row", "line"}  # a serial number can be that of a machine, so these have to run from 1


def is_paper(column: str) -> bool:
    """``Vch No.``, ``Ref. No.`` or ``Vch/Bill No``: the number of a paper that does not say what kind of paper."""
    toks = tokens(column)
    return len(toks) > 1 and toks[-1] in {"no", "number", "num"} and {*toks[:-1]} <= PAPERS | {"bill"} and bool({*toks[:-1]} & PAPERS)


def paper_concept(table_name: str, column: str) -> str:
    """What the papers in a register are: sale for ``Sales Register``, day book for ``Day Book``."""
    telling = " ".join(w for t in tokens(table_name) if singular(w := t.rstrip("0123456789")) not in REGISTERS) or "record"
    named = table_concept(telling)
    if named == "book":
        named = table_concept(table_name, whole=True)
    if named in PARTS_OF and (of := " ".join(w for w in telling.split() if singular(w) not in PARTS_OF)):
        named = f"{table_concept(of)} {named}"  # the lines of sales are not those of purchases
    # A file without a telling name gets a type of its own, or every later register would be read as that type.
    return named if named != "record" else ("voucher" if {"vch", "voucher"} & {*tokens(column)} else "reference") + " entry"


def _counter(column: str) -> str | None:
    toks = tokens(column)
    if len(toks) > 1 and toks[-1] in {"no", "number", "num"}:
        toks = toks[:-1]
    return toks[0] if len(toks) == 1 and toks[0] in COUNTS | MAY_COUNT else None


def may_count(column: str) -> bool:
    """Whether its name is that of a column that counts rows, whatever is in it."""
    return _counter(column) is not None


def counts_rows(column: str, profile: dict) -> bool:
    """``S.No`` or ``Sr. No.``: where a row stands in its file. Row 1 of one file is not row 1 of another."""
    word = _counter(column)
    if word is None or profile["type"] != "integer" or profile["uniqueness"] < 1:
        return False
    return word in COUNTS or profile.get("min") == 1 and profile.get("max") == profile["count"] - profile["nulls"]


def is_own_key(column: str, table_name: str) -> bool:
    """customer_id in a table of customers: the key by its name, also where it repeats in another file."""
    concept = table_concept(table_name)
    return is_id_like(column) and (id_concept(column) or concept) == concept


def names_somebody(column: str) -> bool:
    """``Employee``, ``Emp Code`` or ``Customer Name``: whom or what a row is about. It comes again with the next thing that happens."""
    return singular((id_concept(column) or " ".join(t for t in tokens(column) if t != "name") or "name").split()[-1]) in SOMEBODY


def one_month(columns: list[str], profiles: dict[str, dict]) -> str | None:
    """The column that says which month a whole table is for, as in a salary sheet. A code that is unique in it comes again next month."""
    for c in columns:
        p = profiles[c]
        if norm_name(c) in MONTHS and p["count"] > 1 and p["distinct"] == 1 and not p["nulls"]:
            return c
    return None


def plan_table(table_name: str, columns: list[str], profiles: dict[str, dict],
               existing_concepts: set[str], document: bool = False, rows: list[dict] | None = None,
               repeats: set[str] | None = None, plain: set[str] | None = None, whole: bool = False,
               own_key: str | None = None, about: str | None = None, known: str | None = None,
               kept: dict[str, set[str]] | None = None) -> TablePlan:
    """``repeats`` names the columns that repeat in an earlier table with the same columns, and ``plain`` those that can
    only be a property, because some people may not see them. ``whole`` takes the whole name of the table for its type.
    ``own_key`` is the column that a person chose to identify the records of this table, and ``about`` the type that a person wrote down for it.
    ``known`` is the column that identified the records of this type so far, and ``kept`` gives for a column the types that
    already have it as a property: there it stays one, or the same rows loaded again would be other records."""
    plain = plain or set()
    tconcept = about or table_concept(table_name, whole)
    short = table_concept(table_name)  # ticket_id in service_tickets is the id of a service ticket, if no Ticket is known
    # The months of a customer are a type of their own, and its customer_id is the id of the customer.
    same = {short} if about and about != f"{short} month" and short not in existing_concepts else set()
    # Where such a number already has a type of its own, later files go on feeding it, and no other number takes its place.
    papers = [c for c in columns if is_paper(c)]
    papers = [] if any(id_concept(c) in existing_concepts for c in papers) else [c for c in papers if c not in plain]
    if papers and not about:
        tconcept = paper_concept(table_name, papers[0])
    counted = {c for c in columns if counts_rows(c, profiles[c]) and c not in (own_key, known) and id_concept(c) not in existing_concepts
               and not {tconcept, f"{tconcept} line"} & (kept or {}).get(c, set())}
    id_cols = [c for c in columns if is_id_like(c) and c not in plain | counted]
    complete_unique = [c for c in id_cols
                       if profiles[c]["count"] and profiles[c]["null_rate"] <= 0.05
                       and profiles[c]["uniqueness"] >= 0.98]

    def concept_of(col: str) -> str:
        if col in papers:
            return tconcept
        found = id_concept(col)
        return tconcept if found is None or found in same else found

    month = None if known else one_month(columns, profiles)
    by_chance = {c for c in (columns if month else repeats or ()) if not is_own_key(c, table_name)}
    happens = tconcept.split()[-1] in HAPPENINGS and not known and any(profiles[c]["type"] in ("date", "datetime") for c in columns)
    if happens:
        by_chance |= {c for c in columns if names_somebody(c)}
    chance = next((c for c in columns if c in by_chance and (c in complete_unique or c == columns[0])
                   and profiles[c]["uniqueness"] == 1.0), None)
    complete_unique = [c for c in complete_unique if c not in by_chance]
    key = own_key
    why = f"'{own_key}' was chosen by hand as what identifies each {pascal(tconcept)}" if own_key else ""
    for c in complete_unique if own_key is None else ():
        if concept_of(c) == tconcept:
            key, why = c, f"'{c}' is a complete, unique identifier whose name matches the table ({tconcept})"
            break
    if key is None:
        matches = [c for c in complete_unique if id_concept(c) in existing_concepts]
        if len(matches) == 1:
            key = matches[0]
            why = (f"'{key}' is the only complete, unique identifier and matches the existing "
                   f"'{pascal(id_concept(key) or '')}' object type")
    if key is None and complete_unique:
        key = complete_unique[0]
        why = f"'{key}' is the first complete, unique identifier column"
    dated = date_columns(columns, profiles)
    own_ids = [c for c in id_cols if not (happens and names_somebody(c))]  # an order has a history, but two leaves are not one of the employee
    history = _history_key(own_ids, complete_unique, tconcept, existing_concepts, key, dated[0], rows) if dated and rows and not own_key else None
    if dated and history:
        key = history
        why = f"'{key}' repeats, once for each '{dated[0]}': the rows are the history of one object"
    first = next((c for c in columns if c not in counted), None)
    if key is None and first is not None and first not in by_chance | plain:
        p = profiles[first]
        if p["count"] and p["null_rate"] == 0 and p["uniqueness"] == 1.0 and p["type"] in ("integer", "text", "mixed"):
            key, why = first, f"no identifier-named column; '{first}' is complete and unique"
    if key is None and rows and (name := _technical_name(columns, tconcept, profiles, rows, by_chance | plain, known)):
        key, why = name, f"no identifier-named column; '{name}' is complete and unique, " + (
            f"and identified each {pascal(tconcept)} so far" if name == known else "and no value holds a space, as in names that programs use")
    concept = concept_of(key) if key and not own_key and not about else tconcept
    if not key:
        why = "no complete, unique identifier: each row becomes its own object identified by its content"
        if month:
            why = f"every row is for the month in '{month}', so a code that is unique here comes again in the next one: each row becomes its own object"
        elif happens and chance and chance not in (repeats or ()):
            why = f"each row is one {tconcept}, and whom it is about comes again with the next one: each row becomes its own object"
        elif chance:
            # Neither is named: everyone in the workspace reads this, and the column may be hidden from some.
            why = ("a column that is unique here repeats in an earlier table with the same columns, so it is not the "
                   "key: each row becomes its own object identified by its content")

    mappings: list[ColumnMapping] = []
    link_cols: dict[str, str] = {}
    of_papers = None
    if papers and key not in papers and not about and concept == tconcept and (papers[0] in by_chance or profiles[papers[0]]["uniqueness"] < 0.98):
        # Several rows have the same number, so they are the lines of that paper.
        *most, last = tconcept.split()
        of_papers, concept = (" ".join(most), tconcept) if last in PARTS_OF else (tconcept, f"{tconcept} line")
        if of_papers:
            link_cols[of_papers] = papers[0]
    for c in id_cols:
        if c == key or c in papers:
            continue
        lc = id_concept(c)
        if not lc or lc == concept or lc in same:
            continue
        link_cols[lc] = c
    linked_prefix = {norm_name(lc): lc for lc in link_cols}

    used = {key} if key else set()
    linked_titles: dict[str, str] = {}
    for c in columns:
        p = profiles[c]
        if c == key:
            mappings.append(ColumnMapping(c, "key", concept, property_name(c), "normalize_key", why,
                                          {"uniqueness": p["uniqueness"], "null_rate": p["null_rate"]}))
            continue
        if dated and history and c in dated:
            mappings.append(ColumnMapping(c, "period", concept, property_name(c), "parse_date",
                                          f"'{c}' says {'from' if c == dated[0] else 'until'} when the row is true", {}))
            continue
        if c in counted:
            mappings.append(ColumnMapping(c, "ignored", concept, property_name(c), "none",
                                          f"'{c}' only counts the rows of this file (kept in the raw records)", {}))
            continue
        lc = (of_papers if c == papers[0] else None) if c in papers else id_concept(c) if c in id_cols else None
        if lc and lc in link_cols and link_cols[lc] == c:
            exists = lc in existing_concepts
            mappings.append(ColumnMapping(
                c, "link", lc, property_name(c), "normalize_key",
                f"'{c}' names a {pascal(lc)} identifier: each value links this {pascal(concept)} to that "
                f"{pascal(lc)}" + ("" if exists else f"; the {pascal(lc)} type is new, so referenced "
                                   f"{pascal(lc)} objects start as stubs until their own file arrives"),
                {"distinct": p["distinct"], "null_rate": p["null_rate"], "existing_type": exists}))
            continue
        n = norm_name(c)
        owner = next((lc2 for pref, lc2 in linked_prefix.items() if n.startswith(pref) and len(n) > len(pref)), None)
        if owner and c not in plain:
            rest = c
            toks = tokens(c)
            ctoks = owner.split()
            if toks[: len(ctoks)] == ctoks:
                rest = " ".join(toks[len(ctoks):])
            pname = property_name(rest)
            mappings.append(ColumnMapping(
                c, "linked_property", owner, pname, "identity",
                f"'{c}' is prefixed with '{owner}', so it describes the linked {pascal(owner)}, not the "
                f"{pascal(concept)}", {"type": p["type"]}, through=link_cols[owner]))
            if pname in ("name", "fullName", "title") and owner not in linked_titles:
                linked_titles[owner] = pname
            continue
        if p["type"] == "empty":
            mappings.append(ColumnMapping(c, "ignored", concept, property_name(c), "none",
                                          "column has no values in this file (kept in the raw records)", {}))
            continue
        transform = "parse_number" if p["type"] in ("integer", "decimal") else (
            "parse_date" if p["type"] in ("date", "datetime") else "trim")
        mappings.append(ColumnMapping(c, "property", concept, property_name(c), transform,
                                      f"'{c}' is a {p['type']} attribute of each {pascal(concept)}",
                                      {"type": p["type"], "semantic": p.get("semantic", [])}))
        used.add(c)
    # "Party's Name" in a list of bills repeats: it is the name of somebody else, and the number tells the bills apart.
    others = {c for c in columns if key and norm_name(c) not in (*OWN_NAMES, norm_name(concept) + "name") and norm_name(c).endswith("name")
              and profiles[c]["uniqueness"] < 0.98}
    title = _title_column([m.column for m in mappings if m.kind == "property"], concept, others)
    return TablePlan(concept=concept, type_name=pascal(concept), key_column=key, title_column=title,
                     mappings=mappings, rationale=why, linked_titles=linked_titles, period=dated if history else None,
                     counted=counted)


def document_concept() -> str:
    return "document"


__all__ = ["ColumnMapping", "TablePlan", "plan_table", "property_name", "singular"]

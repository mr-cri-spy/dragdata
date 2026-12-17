"""Explainable schema and ontology discovery for one extracted table.

Rules, in order, with the reason recorded on every mapping:

1. Identifier columns are those named ``<thing> id/number/code/...``. The table's own key is the
   identifier whose concept matches the table name, else one that matches an existing object
   type, else the first unique, complete identifier.
2. Other identifier columns become links to the object type of their concept. If that type
   does not exist yet it is created and its objects start as stubs that later files enrich.
3. Columns prefixed with a linked concept (``account_name`` next to ``account_id``) describe
   the linked object, not the row's own object, and are mapped there.
4. Everything else is a property of the table's object type.

No step uses an LLM, so the same input always gives the same proposal.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .profiling import id_concept, is_id_like, norm_name, pascal, singular, table_concept, tokens

TITLE_HINTS = ("name", "fullname", "title", "companyname", "displayname", "label", "productname",
               "customername", "accountname", "description", "subject")


@dataclass
class ColumnMapping:
    column: str
    kind: str  # key | property | link | linked_property | ignored
    concept: str
    property_name: str
    transform: str
    rationale: str
    evidence: dict = field(default_factory=dict)


@dataclass
class TablePlan:
    concept: str
    type_name: str
    key_column: str | None
    title_column: str | None
    mappings: list[ColumnMapping]
    rationale: str
    linked_titles: dict[str, str] = field(default_factory=dict)  # concept -> column for its title

    def link_concepts(self) -> list[str]:
        return sorted({m.concept for m in self.mappings if m.kind == "link"})


def property_name(column: str) -> str:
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


def plan_table(table_name: str, columns: list[str], profiles: dict[str, dict],
               existing_concepts: set[str], document: bool = False) -> TablePlan:
    tconcept = table_concept(table_name)
    id_cols = [c for c in columns if is_id_like(c)]
    complete_unique = [c for c in id_cols
                       if profiles[c]["count"] and profiles[c]["null_rate"] <= 0.05
                       and profiles[c]["uniqueness"] >= 0.98]

    def concept_of(col: str) -> str:
        return id_concept(col) or tconcept

    key = None
    why = ""
    for c in complete_unique:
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
    if key is None and columns:
        first = columns[0]
        p = profiles[first]
        if p["count"] and p["null_rate"] == 0 and p["uniqueness"] == 1.0 and p["type"] in ("integer", "text", "mixed"):
            key, why = first, f"no identifier-named column; '{first}' is complete and unique"
    concept = concept_of(key) if key else tconcept
    if not key:
        why = "no complete, unique identifier: each row becomes its own object identified by its content"

    mappings: list[ColumnMapping] = []
    link_cols: dict[str, str] = {}
    for c in id_cols:
        if c == key:
            continue
        lc = id_concept(c)
        if not lc or lc == concept:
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
        lc = id_concept(c) if is_id_like(c) else None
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
        if owner:
            rest = c
            toks = tokens(c)
            ctoks = owner.split()
            if toks[: len(ctoks)] == ctoks:
                rest = " ".join(toks[len(ctoks):])
            pname = property_name(rest)
            mappings.append(ColumnMapping(
                c, "linked_property", owner, pname, "identity",
                f"'{c}' is prefixed with '{owner}', so it describes the linked {pascal(owner)}, not the "
                f"{pascal(concept)}", {"type": p["type"]}))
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
    title = _title_column([m.column for m in mappings if m.kind == "property"], concept, set())
    return TablePlan(concept=concept, type_name=pascal(concept), key_column=key, title_column=title,
                     mappings=mappings, rationale=why, linked_titles=linked_titles)


def document_concept() -> str:
    return "document"


__all__ = ["ColumnMapping", "TablePlan", "plan_table", "property_name", "singular"]

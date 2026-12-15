"""Bitemporal knowledge graph: both nodes and arcs carry time.

Every node and every edge is an immutable *version* with:

* valid time      -- ``valid_from`` / ``valid_to`` / ``tax_year``: when the fact is
                     true in the tax-law world;
* system time     -- ``system_recorded_at`` / ``superseded_at``: when DragData
                     learned (and, if ever, retracted) the fact;
* provenance      -- ``source_reference``, ``source_publication_date``,
                     ``jurisdiction``, ``rule_version``;
* trust           -- ``confidence`` and ``verification_status``.

Versions are never overwritten. A correction is a new version that supersedes the
old one in system time, so any past answer can be reproduced with
``snapshot(tax_year, as_of=<when the answer was given>)``.
"""
from __future__ import annotations

import re
from collections import deque
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, date, datetime
from typing import Any, Iterable

import networkx as nx


class VerificationStatus:
    VERIFIED_IRS_FORM = "verified_irs_form"                 # read from the official form PDF
    VERIFIED_IRS_INSTRUCTIONS = "verified_irs_instructions" # read from official instructions
    PRIVATE_RECONCILED = "private_reconciled"               # private-sample validation only; never synthetic-export provenance
    CANDIDATE = "candidate"                                 # plausible, not yet verified
    CONDITIONAL = "conditional"                             # applies only if eligibility facts hold
    ILLUSTRATIVE = "illustrative"                           # demo only, not tax law

    TRUSTED = {VERIFIED_IRS_FORM, VERIFIED_IRS_INSTRUCTIONS, PRIVATE_RECONCILED}


class FrozenDict(dict):
    """A dict that cannot be changed after construction (nested values frozen too)."""

    def _blocked(self, *args: Any, **kwargs: Any) -> None:
        raise TypeError("Version properties are immutable; record a correction with supersede()")

    __setitem__ = __delitem__ = clear = pop = popitem = setdefault = update = _blocked  # type: ignore[assignment]
    __ior__ = _blocked  # type: ignore[assignment]

    def __hash__(self) -> int:  # type: ignore[override]
        return hash(tuple(sorted(self.items(), key=lambda kv: kv[0])))

    def __deepcopy__(self, memo: dict) -> "FrozenDict":
        return self

    def __reduce__(self):  # pickling / copy rebuild from items, not item assignment
        return (FrozenDict, (dict(self),))


def freeze(value: Any) -> Any:
    """Deep, defensive copy into immutable containers."""
    if isinstance(value, dict):
        return FrozenDict({k: freeze(v) for k, v in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(freeze(v) for v in value)
    if isinstance(value, set):
        return frozenset(freeze(v) for v in value)
    return value


@dataclass(frozen=True)
class Temporal:
    valid_from: date
    valid_to: date | None
    system_recorded_at: datetime
    superseded_at: datetime | None = None

    def valid_for_year(self, tax_year: int) -> bool:
        start, end = date(tax_year, 1, 1), date(tax_year, 12, 31)
        return self.valid_from <= start and (self.valid_to is None or self.valid_to >= end)

    def known_at(self, instant: datetime) -> bool:
        return self.system_recorded_at <= instant and (
            self.superseded_at is None or instant < self.superseded_at
        )


@dataclass(frozen=True)
class Provenance:
    source_reference: str
    source_title: str
    source_publication_date: str | None = None
    jurisdiction: str = "US-federal"
    confidence: float = 1.0
    verification_status: str = VerificationStatus.CANDIDATE
    note: str = ""


@dataclass(frozen=True)
class NodeVersion:
    node_id: str            # logical identity, stable across years
    version_id: str         # deterministic primary key for this version
    kind: str
    label: str
    tax_year: int | None
    temporal: Temporal
    provenance: Provenance
    properties: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "properties", freeze(self.properties))


@dataclass(frozen=True)
class EdgeVersion:
    edge_id: str            # logical identity of the arc
    version_id: str
    source: str             # logical node ids
    target: str
    relationship: str
    tax_year: int | None
    rule_version: str | None
    temporal: Temporal
    provenance: Provenance
    conditional: bool = False
    condition: str = ""
    properties: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "properties", freeze(self.properties))


def _flat(obj: Any) -> dict[str, Any]:
    raw = asdict(obj)
    out: dict[str, Any] = {}
    for key, value in raw.items():
        if key in ("temporal", "provenance"):
            for k, v in value.items():
                out[k] = v.isoformat() if isinstance(v, (date, datetime)) else v
        elif key == "properties":
            out.update(value)
        else:
            out[key] = value
    return out


class TemporalKnowledgeGraph:
    """Append-only store of node and edge versions with time-sliced views."""

    def __init__(self) -> None:
        self.nodes: list[NodeVersion] = []
        self.edges: list[EdgeVersion] = []

    # ---- writes (append only) -------------------------------------------
    def add_node(self, node: NodeVersion) -> None:
        if any(n.version_id == node.version_id for n in self.nodes):
            raise ValueError(f"Duplicate node version {node.version_id}")
        self.nodes.append(node)

    def add_edge(self, edge: EdgeVersion) -> None:
        if any(e.version_id == edge.version_id for e in self.edges):
            raise ValueError(f"Duplicate edge version {edge.version_id}")
        self.edges.append(edge)

    def supersede(self, version_id: str, at: datetime, replacement: NodeVersion | EdgeVersion) -> None:
        """Record a correction: close the old version in system time, append the new one.

        The target must be the currently active version; the replacement is recorded at
        exactly ``at`` so there is no instant where both, or neither, are known. The two
        writes are validated first and then applied together.
        """
        is_node = isinstance(replacement, NodeVersion)
        # Typed as Any: a correction applies to nodes or edges alike, and both share these fields.
        collection: list[Any] = self.nodes if is_node else self.edges
        idx = next((i for i, item in enumerate(collection) if item.version_id == version_id), None)
        if idx is None:
            other: list[Any] = self.edges if is_node else self.nodes
            if any(item.version_id == version_id for item in other):
                raise TypeError(f"{version_id} and its replacement must both be nodes or both be edges")
            raise KeyError(version_id)
        item = collection[idx]
        if item.temporal.superseded_at is not None:
            raise ValueError(f"{version_id} was already superseded at "
                             f"{item.temporal.superseded_at.isoformat()}; correct the active version instead")
        identity = ("node_id",) if is_node else ("edge_id", "source", "target", "relationship")
        changed = [a for a in identity if getattr(item, a) != getattr(replacement, a)]
        if changed:
            raise ValueError(f"A correction cannot change identity: {', '.join(changed)}")
        if at < item.temporal.system_recorded_at:
            raise ValueError("A correction cannot predate the version it corrects")
        if any(x.version_id == replacement.version_id for x in collection):
            raise ValueError(f"Duplicate {'node' if is_node else 'edge'} version {replacement.version_id}")
        closed = replace(item.temporal, superseded_at=at)
        new_temporal = replace(replacement.temporal, system_recorded_at=at, superseded_at=None)
        collection[idx] = replace(item, temporal=closed)
        collection.append(replace(replacement, temporal=new_temporal))

    # ---- reads ----------------------------------------------------------
    def snapshot(self, tax_year: int, as_of: datetime | None = None) -> nx.MultiDiGraph:
        """The graph exactly as it applied to ``tax_year``, as DragData knew it at ``as_of``."""
        instant = as_of or datetime.now(UTC)
        g = nx.MultiDiGraph(tax_year=tax_year, as_of=instant.isoformat())
        for n in self.nodes:
            if n.temporal.valid_for_year(tax_year) and n.temporal.known_at(instant):
                if n.node_id in g:
                    raise ValueError(f"Two versions of {n.node_id} are valid for {tax_year}")
                g.add_node(n.node_id, **_flat(n))
        for e in self.edges:
            if (e.temporal.valid_for_year(tax_year) and e.temporal.known_at(instant)
                    and e.source in g and e.target in g):
                g.add_edge(e.source, e.target, key=e.version_id, **_flat(e))
        return g

    def node_history(self, node_id: str) -> list[dict[str, Any]]:
        return [_flat(n) for n in sorted(
            (n for n in self.nodes if n.node_id == node_id),
            key=lambda n: (n.temporal.valid_from, n.temporal.system_recorded_at))]

    def edge_history(self, edge_id: str) -> list[dict[str, Any]]:
        return [_flat(e) for e in sorted(
            (e for e in self.edges if e.edge_id == edge_id),
            key=lambda e: (e.temporal.valid_from, e.temporal.system_recorded_at))]

    def years(self) -> list[int]:
        return sorted({n.tax_year for n in self.nodes if n.tax_year is not None})

    def earliest_knowledge(self) -> datetime | None:
        """When the earliest retained version was recorded. Before this instant the graph knows nothing."""
        versions: list[NodeVersion | EdgeVersion] = [*self.nodes, *self.edges]
        instants = [v.temporal.system_recorded_at for v in versions]
        return min(instants) if instants else None

    def retention_note(self, instant: datetime) -> str:
        """Why a question about ``instant`` has no answer, when it predates everything retained."""
        first = self.earliest_knowledge()
        if first is None or instant >= first:
            return ""
        return (f" This catalogue was recorded at {first.isoformat()}; earlier catalogue states are "
                "not retained, so DragData cannot say what it knew before then.")


# ---- traversal ------------------------------------------------------------

def flow_view(g: nx.MultiDiGraph, relationships: set[str] | None) -> nx.MultiDiGraph:
    if relationships is None:
        return g
    view = nx.MultiDiGraph(**g.graph)
    view.add_nodes_from(g.nodes(data=True))
    view.add_edges_from((s, t, k, d) for s, t, k, d in g.edges(keys=True, data=True)
                        if d.get("relationship") in relationships)
    return view


def lineage(g: nx.MultiDiGraph, start: str, direction: str = "downstream",
            max_depth: int = 40, relationships: set[str] | None = None) -> dict[str, Any]:
    """All paths from ``start`` to terminal nodes, with every arc's rule and evidence.

    ``downstream``: source field -> output fields (what does this value affect?)
    ``upstream``:   output field -> sources (why does this value exist?)
    """
    if start not in g:
        raise KeyError(start)
    g = flow_view(g, relationships)
    succ = g.successors if direction == "downstream" else g.predecessors
    paths: list[list[str]] = []
    queue: deque[list[str]] = deque([[start]])
    while queue:
        path = queue.popleft()
        nxt = [n for n in succ(path[-1]) if n not in path]
        if not nxt or len(path) > max_depth:
            if len(path) > 1:
                paths.append(path)
            continue
        for n in nxt:
            queue.append(path + [n])

    def arcs(a: str, b: str) -> list[dict[str, Any]]:
        s, t = (a, b) if direction == "downstream" else (b, a)
        return [dict(d) for d in g.get_edge_data(s, t).values()]

    steps = []
    for path in paths:
        hops = []
        for a, b in zip(path, path[1:]):
            for arc in arcs(a, b):
                hops.append({"from": a, "to": b, **arc})
        steps.append({"nodes": [dict(id=n, **g.nodes[n]) for n in path], "arcs": hops,
                      "trusted": all(h["verification_status"] in VerificationStatus.TRUSTED
                                     for h in hops),
                      "conditional": any(h.get("conditional") for h in hops)})
    touched = {n for p in paths for n in p} or {start}
    return {
        "start": start, "direction": direction, "tax_year": g.graph["tax_year"],
        "as_of": g.graph["as_of"], "path_count": len(paths), "paths": steps,
        "terminals": sorted({p[-1] for p in paths}),
        "nodes": [dict(id=n, **g.nodes[n]) for n in touched],
    }


def compare_years(kg: TemporalKnowledgeGraph, start: str, years: Iterable[int],
                  direction: str = "downstream", as_of: datetime | None = None,
                  relationships: set[str] | None = None) -> dict[str, Any]:
    """Traverse the same logical node in several years and diff the results."""
    per_year: dict[int, dict[str, Any]] = {}
    arc_sets: dict[int, dict[str, dict[str, Any]]] = {}
    node_sets: dict[int, dict[str, dict[str, Any]]] = {}
    for y in years:
        g = kg.snapshot(y, as_of)
        if start not in g:
            per_year[y] = {"present": False}
            arc_sets[y], node_sets[y] = {}, {}
            continue
        res = lineage(g, start, direction, relationships=relationships)
        per_year[y] = {"present": True, "terminals": res["terminals"], "path_count": res["path_count"]}
        # keyed by endpoints AND relationship so parallel arcs never overwrite each other
        arc_sets[y] = {f'{h["from"]}->{h["to"]}|{h["relationship"]}': h for p in res["paths"] for h in p["arcs"]}
        node_sets[y] = {n["id"]: n for n in res["nodes"]}
    ys = sorted(per_year)
    changes: list[dict[str, Any]] = []
    if len(ys) >= 2:
        a, b = ys[0], ys[-1]
        # A year with no calculation rules (2026 carries printed-line identity only) cannot
        # show that an arc was removed: absence there means "not modelled", not "repealed".
        unmodelled = [y for y in (a, b) if not _has_calculations(kg, y, as_of)]
        if unmodelled:
            for y in unmodelled:
                changes.append({"type": "rules_not_modelled", "year": y,
                                "note": "No calculation rules are catalogued for this year; "
                                        "arcs are not compared"})
            arc_sets[a], arc_sets[b] = {}, {}
        for full_key in sorted(set(arc_sets[a]) | set(arc_sets[b])):
            # A missing arc is an empty dict (falsy, like None before), so every branch below is typed.
            ea, eb = arc_sets[a].get(full_key, {}), arc_sets[b].get(full_key, {})
            key, rel = full_key.split("|", 1)
            if ea and not eb:
                changes.append({"relationship": rel, "type": "arc_removed", "arc": key, "rule_version": ea.get("rule_version")})
            elif eb and not ea:
                changes.append({"relationship": rel, "type": "arc_added", "arc": key, "rule_version": eb.get("rule_version"),
                                "source": eb.get("source_reference")})
            elif _semantic(ea) != _semantic(eb) and _semantic(ea, layout_free=True) == _semantic(eb, layout_free=True):
                changes.append({"relationship": rel, "type": "layout_changed", "arc": key, "from": ea.get("rule_version"),
                                "to": eb.get("rule_version"), "source": eb.get("source_reference"),
                                "note": "Same computation; only printed line references were renumbered"})
            elif _semantic(ea) != _semantic(eb):
                changes.append({"relationship": rel, "type": "rule_changed", "arc": key, "from": ea.get("rule_version"),
                                "to": eb.get("rule_version"), "source": eb.get("source_reference")})
            else:
                changes.append({"relationship": rel, "type": "unchanged", "arc": key, "rule_version": eb.get("rule_version")})
        for nid in sorted(set(node_sets[a]) & set(node_sets[b])):
            pa, pb = node_sets[a][nid], node_sets[b][nid]
            for prop in ("printed_line", "parameter_value", "formula"):
                if pa.get(prop) != pb.get(prop) and (pa.get(prop) or pb.get(prop)):
                    changes.append({"type": "node_property_changed", "node": nid, "property": prop,
                                    "from": pa.get(prop), "to": pb.get(prop),
                                    "source": pb.get("source_reference")})
    return {"start": start, "years": per_year, "changes": changes}


def _has_calculations(kg: TemporalKnowledgeGraph, year: int, as_of: datetime | None) -> bool:
    return any(d["kind"] == "Calculation" for _, d in kg.snapshot(year, as_of).nodes(data=True))


_LINE_REF = re.compile(r"line(\d+)[a-z]?")


def _semantic(arc: dict[str, Any], layout_free: bool = False) -> tuple:
    """What an arc *means*. With layout_free, printed-line suffixes (11 vs 11a/11b) are ignored."""
    formula = arc.get("formula")
    if layout_free and formula:
        formula = _LINE_REF.sub(r"line\1", formula)
    return (arc.get("relationship"), formula, arc.get("parameter_value"),
            arc.get("conditional"), arc.get("condition"))

"""RDF serialisation of the temporal graph + SHACL validation.

Edges are reified as dd:Arc resources so each assertion retains its own
bitemporal scope and provenance. A second, direct OWL object-property triple
makes the domain relationship queryable; the reified arc remains authoritative
for temporal and audit metadata.
"""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from urllib.parse import quote

from rdflib import RDF, XSD, Graph, Literal, Namespace, URIRef

from .temporal_kg import EdgeVersion, NodeVersion, Temporal, TemporalKnowledgeGraph

DD = Namespace("https://dragdata.mashnu.ai/ontology/temporal#")
TAX = Namespace("https://dragdata.dev/ontology/tax#")
RES = Namespace("https://dragdata.mashnu.ai/resource/")
SHAPES = Path(__file__).parent / "ontology" / "temporal-shapes.ttl"

_DOMAIN_CLASS_BY_KIND = {
    "TaxYear": "TaxYear",
    "TaxField": "SourceFieldVersion",
    "Evidence": "EvidenceAssertion",
    "TaxRule": "TaxRule",
    "Calculation": "Calculation",
    "RuleVersion": "TaxRuleVersion",
    "OutputField": "OutputFieldVersion",
}

# (OWL property, invert runtime endpoints). These mappings are deliberately
# explicit: a new runtime relationship must be reviewed before RDF projection.
_OBJECT_PROPERTY_BY_RELATIONSHIP = {
    "INPUT_TO": ("consumes", True),
    "PRODUCES": ("produces", False),
    "MAPS_TO": ("mapsTo", False),
    "GOVERNED_BY": ("usesRuleVersion", False),
    "VALID_FOR": ("validFor", False),
}


def _uri(text: str) -> URIRef:
    """Injective IRI for a version id: percent-encode everything outside unreserved chars."""
    return RES[quote(text, safe="")]


def _date(g: Graph, s: URIRef, p: URIRef, v) -> None:
    if v is not None:
        value = v.isoformat()
        g.add((s, p, Literal(value, datatype=XSD.date if len(value) == 10 else XSD.dateTime)))


def _intersect(a, b) -> Temporal | None:
    """Shared bitemporal scope of two scopes, or None if they never coincide.

    Valid time is a closed date interval (``valid_to`` is inclusive, as in
    ``Temporal.valid_for_year``); system time is half-open ``[recorded, superseded)``,
    as in ``Temporal.known_at``. ``None`` means open-ended.
    """
    def lower_of(x, y):
        return y if x is None else x if y is None else min(x, y)

    valid_from = max(a.valid_from, b.valid_from)
    valid_to = lower_of(a.valid_to, b.valid_to)
    recorded = max(a.system_recorded_at, b.system_recorded_at)
    superseded = lower_of(a.superseded_at, b.superseded_at)
    if valid_to is not None and valid_from > valid_to:
        return None
    if superseded is not None and recorded >= superseded:
        return None
    return Temporal(valid_from, valid_to, recorded, superseded)


def _endpoint_versions(
    versions: dict[str, list[NodeVersion]], logical_id: str, edge: EdgeVersion
) -> list[NodeVersion]:
    """Every node version whose bitemporal scope overlaps the arc's scope.

    An arc can outlive one version of its endpoint: when a node is corrected
    with ``supersede()`` the arc is still asserted while first the original and
    then the corrected version is current. Both are returned, so neither the
    historical nor the corrected state loses its relationship. No overlap at
    all means the arc points at nothing that was ever true with it, and the
    export fails closed.
    """
    matches = sorted(
        (node for node in versions.get(logical_id, []) if _intersect(node.temporal, edge.temporal)),
        key=lambda node: (node.temporal.system_recorded_at, node.version_id),
    )
    if not matches:
        raise ValueError(
            f"No temporally compatible node version for edge endpoint {logical_id!r} "
            f"on edge {edge.version_id!r}"
        )
    return matches


def to_rdf(kg: TemporalKnowledgeGraph) -> Graph:
    g = Graph()
    g.bind("dd", DD)
    g.bind("tax", TAX)
    g.bind("res", RES)
    versions: dict[str, list[NodeVersion]] = {}
    for node in kg.nodes:
        versions.setdefault(node.node_id, []).append(node)

    for n in kg.nodes:
        s = _uri(n.version_id)
        g.add((s, RDF.type, DD.NodeVersion))
        try:
            domain_class = _DOMAIN_CLASS_BY_KIND[n.kind]
        except KeyError as exc:
            raise ValueError(f"No OWL domain-class mapping for runtime kind {n.kind!r}") from exc
        g.add((s, RDF.type, TAX[domain_class]))
        if n.kind == "TaxRule" and n.properties.get("parameter_value") is not None:
            g.add((s, RDF.type, TAX.RuleParameter))
        g.add((s, DD.kind, Literal(n.kind)))
        g.add((s, DD.logicalId, Literal(n.node_id)))
        g.add((s, DD.label, Literal(n.label)))
        _common(g, s, n.temporal, n.provenance)
        if n.properties.get("printed_line") is not None:
            g.add((s, DD.printedLine, Literal(str(n.properties["printed_line"]))))

    for e in kg.edges:
        s = _uri(e.version_id)
        g.add((s, RDF.type, DD.Arc))
        g.add((s, DD.relationship, Literal(e.relationship)))
        g.add((s, DD.fromLogical, Literal(e.source)))
        g.add((s, DD.toLogical, Literal(e.target)))
        if e.rule_version:
            g.add((s, DD.ruleVersion, Literal(e.rule_version)))
        g.add((s, DD.conditional, Literal(bool(e.conditional))))
        _common(g, s, e.temporal, e.provenance)

        try:
            property_name, inverse = _OBJECT_PROPERTY_BY_RELATIONSHIP[e.relationship]
        except KeyError as exc:
            raise ValueError(
                f"No OWL object-property mapping for runtime relationship {e.relationship!r}"
            ) from exc
        sources = _endpoint_versions(versions, e.source, e)
        targets = _endpoint_versions(versions, e.target, e)
        # Link the arc to the exact versions it was projected onto, so every
        # direct OWL triple can be traced back to its authoritative arc.
        for node in sources:
            g.add((s, DD.fromVersion, _uri(node.version_id)))
        for node in targets:
            g.add((s, DD.toVersion, _uri(node.version_id)))
        projected = 0
        for source in sources:
            for target in targets:
                shared = _intersect(source.temporal, target.temporal)
                if shared is None or _intersect(shared, e.temporal) is None:
                    continue
                projected += 1
                pair = (_uri(target.version_id), _uri(source.version_id)) if inverse else (
                    _uri(source.version_id), _uri(target.version_id)
                )
                g.add((pair[0], TAX[property_name], pair[1]))
        if not projected:
            raise ValueError(
                f"Edge {e.version_id!r}: no source and target versions were true at the same time"
            )
    return g


def _common(g: Graph, s: URIRef, t, p) -> None:
    _date(g, s, DD.validFrom, t.valid_from)
    _date(g, s, DD.validTo, t.valid_to)
    _date(g, s, DD.systemRecordedAt, t.system_recorded_at)
    _date(g, s, DD.supersededAt, t.superseded_at)
    g.add((s, DD.sourceTitle, Literal(p.source_title)))
    if p.source_publication_date is not None:
        g.add((s, DD.sourcePublicationDate, Literal(p.source_publication_date)))
    g.add((s, DD.jurisdiction, Literal(p.jurisdiction)))
    g.add((s, DD.confidence, Literal(Decimal(str(p.confidence)), datatype=XSD.decimal)))
    g.add((s, DD.verificationStatus, Literal(p.verification_status)))
    g.add((s, DD.note, Literal(p.note)))
    if p.source_reference:
        g.add((s, DD.sourceReference, Literal(p.source_reference, datatype=XSD.anyURI)))


def validate(g: Graph) -> tuple[bool, str]:
    from pyshacl import validate as shacl

    conforms, _, text = shacl(g, shacl_graph=Graph().parse(SHAPES), inference="none")
    return bool(conforms), text

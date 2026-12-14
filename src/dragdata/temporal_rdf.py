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

from .temporal_kg import EdgeVersion, NodeVersion, TemporalKnowledgeGraph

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


def _endpoint_version(
    versions: dict[str, list[NodeVersion]], logical_id: str, edge: EdgeVersion
) -> NodeVersion:
    """Resolve an edge endpoint to the node version whose temporal scope contains the arc."""
    candidates = []
    for node in versions.get(logical_id, []):
        if node.temporal.valid_from > edge.temporal.valid_from:
            continue
        if node.temporal.valid_to is not None and (
            edge.temporal.valid_to is None or node.temporal.valid_to < edge.temporal.valid_to
        ):
            continue
        if node.temporal.system_recorded_at > edge.temporal.system_recorded_at:
            continue
        if node.temporal.superseded_at is not None and (
            edge.temporal.superseded_at is None
            or node.temporal.superseded_at < edge.temporal.superseded_at
        ):
            continue
        candidates.append(node)
    if not candidates:
        raise ValueError(
            f"No temporally compatible node version for edge endpoint {logical_id!r} "
            f"on edge {edge.version_id!r}"
        )
    return max(candidates, key=lambda item: item.temporal.system_recorded_at)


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
        source = _endpoint_version(versions, e.source, e)
        target = _endpoint_version(versions, e.target, e)
        subject, obj = (_uri(target.version_id), _uri(source.version_id)) if inverse else (
            _uri(source.version_id), _uri(target.version_id)
        )
        g.add((subject, TAX[property_name], obj))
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

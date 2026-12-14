"""RDF serialisation of the temporal graph + SHACL validation.

Edges are reified as `dd:Arc` resources so each arc can carry its own valid
time, system time, rule version and provenance — something a plain RDF triple
cannot do. (RDF-star would also work; plain reification keeps tooling simple.)
"""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from urllib.parse import quote

from rdflib import RDF, XSD, Graph, Literal, Namespace, URIRef

from .temporal_kg import TemporalKnowledgeGraph

DD = Namespace("https://dragdata.mashnu.ai/ontology/temporal#")
TAX = Namespace("https://dragdata.dev/ontology/tax#")

_DOMAIN_CLASS_BY_KIND = {
    "TaxYear": "TaxYear",
    "TaxField": "SourceFieldVersion",
    "Evidence": "EvidenceAssertion",
    "TaxRule": "TaxRule",
    "Calculation": "Calculation",
    "RuleVersion": "TaxRuleVersion",
    "OutputField": "OutputFieldVersion",
}
RES = Namespace("https://dragdata.mashnu.ai/resource/")
SHAPES = Path(__file__).parent / "ontology" / "temporal-shapes.ttl"


def _uri(text: str) -> URIRef:
    """Injective IRI for a version id: percent-encode everything outside unreserved chars."""
    return RES[quote(text, safe="")]


def _date(g: Graph, s: URIRef, p: URIRef, v) -> None:
    if v is not None:
        g.add((s, p, Literal(v.isoformat(), datatype=XSD.date if len(v.isoformat()) == 10 else XSD.dateTime)))


def to_rdf(kg: TemporalKnowledgeGraph) -> Graph:
    g = Graph()
    g.bind("dd", DD)
    g.bind("tax", TAX)
    g.bind("res", RES)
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

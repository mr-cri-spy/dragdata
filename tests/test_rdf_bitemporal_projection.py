"""Regression tests for projecting bitemporal arcs into direct OWL triples.

Covers defects found in review of PR #28: export failed on any corrected node,
direct triples could not be traced to their arc, interval boundaries, and
OWL domain/range conformance of the projected triples.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest
from rdflib import OWL, RDF, RDFS, Graph
from rdflib.collection import Collection

from dragdata.scenarios import NODE_ID, correction_graph
from dragdata.tax_catalog import build_catalog
from dragdata.temporal_kg import (
    EdgeVersion,
    NodeVersion,
    Provenance,
    Temporal,
    TemporalKnowledgeGraph,
)
from dragdata.temporal_rdf import DD, TAX, _OBJECT_PROPERTY_BY_RELATIONSHIP, _uri, to_rdf, validate

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
PROV = Provenance("https://example.invalid/synthetic", "Synthetic test fixture")
Y2025 = (date(2025, 1, 1), date(2025, 12, 31))


def _node(node_id, version, valid=Y2025, recorded=T0, superseded=None, kind="TaxField"):
    return NodeVersion(node_id, version, kind, node_id, 2025,
                       Temporal(valid[0], valid[1], recorded, superseded), PROV)


def _edge(valid=Y2025, recorded=T0, superseded=None, relationship="PRODUCES"):
    return EdgeVersion("e", "e@1", "a", "b", relationship, 2025, "rv",
                       Temporal(valid[0], valid[1], recorded, superseded), PROV)


def _graph(*nodes, edge=None):
    kg = TemporalKnowledgeGraph()
    for node in nodes:
        kg.add_node(node)
    kg.add_edge(edge or _edge())
    return kg


def test_corrected_node_exports_and_keeps_both_versions_linked():
    kg = correction_graph()
    graph = to_rdf(kg)
    ok, report = validate(graph)
    assert ok, report
    arc = next(e for e in kg.edges if e.source == NODE_ID and e.relationship == "INPUT_TO"
               and e.tax_year == 2025)
    versions = [n for n in kg.nodes if n.node_id == NODE_ID and n.tax_year == 2025]
    assert len(versions) == 2  # first-published and corrected
    linked = set(graph.objects(_uri(arc.version_id), DD.fromVersion))
    assert linked == {_uri(v.version_id) for v in versions}
    calc = next(iter(graph.objects(_uri(arc.version_id), DD.toVersion)))
    for version in versions:
        assert (calc, TAX.consumes, _uri(version.version_id)) in graph


def test_every_direct_triple_traces_back_to_an_arc():
    for kg in (build_catalog()[0], correction_graph()):
        graph = to_rdf(kg)
        for edge in kg.edges:
            prop, inverse = _OBJECT_PROPERTY_BY_RELATIONSHIP[edge.relationship]
            arc = _uri(edge.version_id)
            froms = set(graph.objects(arc, DD.fromVersion))
            tos = set(graph.objects(arc, DD.toVersion))
            assert froms and tos
            for subject, obj in graph.subject_objects(TAX[prop]):
                src, tgt = (obj, subject) if inverse else (subject, obj)
                if src in froms and tgt in tos:
                    break
            else:
                pytest.fail(f"arc {edge.version_id} produced no traceable triple")
        # Conversely, each direct triple is backed by some arc linking those versions.
        backed = set()
        for edge in kg.edges:
            prop, inverse = _OBJECT_PROPERTY_BY_RELATIONSHIP[edge.relationship]
            arc = _uri(edge.version_id)
            for src in graph.objects(arc, DD.fromVersion):
                for tgt in graph.objects(arc, DD.toVersion):
                    backed.add((tgt, TAX[prop], src) if inverse else (src, TAX[prop], tgt))
        direct = {t for prop, _ in _OBJECT_PROPERTY_BY_RELATIONSHIP.values()
                  for t in graph.triples((None, TAX[prop], None))}
        assert direct <= backed


def test_valid_time_boundary_is_inclusive():
    one_day = (date(2024, 1, 1), date(2025, 1, 1))
    to_rdf(_graph(_node("a", "a@1", valid=one_day), _node("b", "b@1")))
    day_before = (date(2024, 1, 1), date(2024, 12, 31))
    with pytest.raises(ValueError, match="No temporally compatible node version"):
        to_rdf(_graph(_node("a", "a@1", valid=day_before), _node("b", "b@1")))


def test_system_time_boundary_is_half_open():
    edge = _edge(recorded=T0 + timedelta(hours=1))
    superseded_exactly_then = _node("a", "a@1", superseded=T0 + timedelta(hours=1))
    with pytest.raises(ValueError, match="No temporally compatible node version"):
        to_rdf(_graph(superseded_exactly_then, _node("b", "b@1"), edge=edge))
    still_current = _node("a", "a@1", superseded=T0 + timedelta(hours=1, seconds=1))
    to_rdf(_graph(still_current, _node("b", "b@1"), edge=edge))


def test_recorded_after_arc_closed_is_not_linked():
    edge = _edge(superseded=T0 + timedelta(hours=1))
    late = _node("a", "a@late", recorded=T0 + timedelta(hours=1))
    with pytest.raises(ValueError, match="No temporally compatible node version"):
        to_rdf(_graph(late, _node("b", "b@1"), edge=edge))


def test_endpoints_never_true_together_fail_closed():
    edge = _edge(superseded=T0 + timedelta(hours=2))
    source = _node("a", "a@1", superseded=T0 + timedelta(hours=1))
    target = _node("b", "b@1", recorded=T0 + timedelta(hours=1))
    with pytest.raises(ValueError, match="no source and target versions"):
        to_rdf(_graph(source, target, edge=edge))


def test_missing_endpoint_fails_closed():
    with pytest.raises(ValueError, match="No temporally compatible node version"):
        to_rdf(_graph(_node("b", "b@1")))


def test_version_iris_are_unique():
    kg = build_catalog()[0]
    ids = [n.version_id for n in kg.nodes] + [e.version_id for e in kg.edges]
    assert len({_uri(i) for i in ids}) == len(ids)


def _class_closure(ontology: Graph, classes):
    todo = list(classes)
    seen = set(todo)
    while todo:
        for parent in ontology.objects(todo.pop(), RDFS.subClassOf):
            if parent not in seen:
                seen.add(parent)
                todo.append(parent)
    return seen


def _allowed(ontology: Graph, cls):
    union = ontology.value(cls, OWL.unionOf)
    return set(Collection(ontology, union)) if union is not None else {cls}


def test_direct_triples_respect_owl_domain_and_range():
    from pathlib import Path

    ontology = Graph().parse(Path(__file__).resolve().parents[1] / "ontology" / "tax-core.ttl")
    graph = to_rdf(build_catalog()[0])
    for prop, _ in _OBJECT_PROPERTY_BY_RELATIONSHIP.values():
        domain = _allowed(ontology, ontology.value(TAX[prop], RDFS.domain))
        range_ = _allowed(ontology, ontology.value(TAX[prop], RDFS.range))
        for subject, obj in graph.subject_objects(TAX[prop]):
            if OWL.Thing not in domain:
                assert domain & _class_closure(ontology, graph.objects(subject, RDF.type)), (prop, subject)
            assert range_ & _class_closure(ontology, graph.objects(obj, RDF.type)), (prop, obj)

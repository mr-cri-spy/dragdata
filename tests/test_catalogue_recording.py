"""When DragData recorded its catalogue, and what an "as known on" question before then returns.

Review finding on #105: every catalogue version was stamped 2026-12-11, so a question about
2026-12-12 was answered with knowledge recorded on 2026-12-15. The stamp is now the instant the
current content was recorded, earlier instants are refused with the reason, and a content
digest makes any later change of the catalogue record its own instant.
"""
from dataclasses import replace
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from dragdata.api import app
from dragdata.calc_engine import KnowledgeUnavailable, run_case, synthetic_case
from dragdata.foundry_export import knowledge_instant
from dragdata.tax_catalog import CATALOGUE_CONTENT_SHA256, RECORDED, build_catalog, catalogue_content_digest

client = TestClient(app)

# After the first catalogue (2026-12-11) and before the content recorded at RECORDED.
EARLIER = datetime(2026, 12, 12, tzinfo=UTC)


def test_content_change_needs_its_own_recording_instant():
    assert catalogue_content_digest() == CATALOGUE_CONTENT_SHA256, (
        "The catalogue content changed. Record the change: set tax_catalog.RECORDED to the instant of "
        "the change (UTC) and CATALOGUE_CONTENT_SHA256 to tax_catalog.catalogue_content_digest().")


def test_every_published_version_is_recorded_at_the_stamp():
    kg, _ = build_catalog()
    versions = (*kg.nodes, *kg.edges)
    assert {v.temporal.system_recorded_at for v in versions} == {RECORDED}
    assert not any(v.temporal.superseded_at for v in versions)
    assert knowledge_instant(kg) == RECORDED == kg.earliest_knowledge()


def test_digest_ignores_record_time_and_detects_content_changes():
    kg, calcs = build_catalog()
    base = catalogue_content_digest(kg, calcs)
    i = next(i for i, n in enumerate(kg.nodes) if n.version_id == "param:salt-limit@2025")
    node = kg.nodes[i]
    kg.nodes[i] = replace(node, temporal=replace(node.temporal,
                                                 system_recorded_at=datetime(2030, 1, 1, tzinfo=UTC)))
    assert catalogue_content_digest(kg, calcs) == base
    kg.nodes[i] = replace(node, properties={**node.properties, "parameter_value": 1})
    assert catalogue_content_digest(kg, calcs) != base
    kg.nodes[i] = replace(node, provenance=replace(node.provenance, source_publication_date="2099"))
    assert catalogue_content_digest(kg, calcs) != base
    kg.nodes[i] = node
    key = ("s8812-line14", 2025)
    changed = {**calcs, key: replace(calcs[key], inputs=calcs[key].inputs[:1])}
    assert catalogue_content_digest(kg, changed) != base


def test_knowledge_recorded_later_is_not_shown_as_known_earlier():
    kg, _ = build_catalog()
    assert kg.snapshot(2025, EARLIER).number_of_nodes() == 0
    # Schedule 8812 Part I was added on 2026-12-15; it is known from RECORDED onwards.
    assert "calc:s8812-line14" in kg.snapshot(2025, RECORDED)
    assert kg.retention_note(RECORDED) == ""
    with pytest.raises(KnowledgeUnavailable, match="earlier catalogue states are not retained"):
        run_case(synthetic_case(2025), as_of=EARLIER)
    assert run_case(synthetic_case(2025), as_of=RECORDED)["as_of"] == RECORDED.isoformat()


@pytest.mark.parametrize("path, params", [
    ("/v2/lineage/out:1040:agi", {"tax_year": 2025}),
    ("/v2/calculate/synthetic", {"tax_year": 2025}),
])
def test_api_refuses_an_earlier_as_of_and_says_why(path, params):
    r = client.get(path, params={**params, "as_of": "2026-12-12T00:00:00Z"})
    assert r.status_code == 422
    assert "as of 2026-12-12T00:00:00+00:00" in r.text
    assert f"This catalogue was recorded at {RECORDED.isoformat()}" in r.text and "not retained" in r.text
    assert client.get(path, params={**params, "as_of": RECORDED.isoformat()}).status_code == 200

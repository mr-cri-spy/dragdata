"""The Render Blueprint must never deploy on its own.

Render's Blueprint reference disables automatic deploys with ``autoDeployTrigger: 'off'``;
its API marks the older ``autoDeploy`` field as deprecated. An unquoted ``off`` would be
read by YAML as the boolean false, so the value must stay the string "off".
"""
from __future__ import annotations

from pathlib import Path

import yaml

BLUEPRINT = Path(__file__).resolve().parents[1] / "render.yaml"


def _service() -> dict:
    spec = yaml.safe_load(BLUEPRINT.read_text(encoding="utf-8"))
    services = spec["services"]
    assert len(services) == 1, "one free demo web service"
    return services[0]


def test_blueprint_deploys_main_only_when_triggered_by_hand():
    service = _service()
    assert service["branch"] == "main"
    assert service["autoDeployTrigger"] == "off"  # the string, not YAML's boolean false
    assert "autoDeploy" not in service  # deprecated; never alongside autoDeployTrigger


def test_blueprint_stays_on_the_free_synthetic_demo_shape():
    service = _service()
    assert (service["type"], service["runtime"], service["plan"]) == ("web", "docker", "free")
    assert service["numInstances"] == 1
    assert service["healthCheckPath"] == "/health"
    assert (BLUEPRINT.parent / service["dockerfilePath"]).is_file()
    # No paid add-ons: disks, databases and extra services are not declared.
    assert set(yaml.safe_load(BLUEPRINT.read_text(encoding="utf-8"))) == {"services"}
    assert "disk" not in service

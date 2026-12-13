import json
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker

from dragdata.okf_bundle import build_bundle
from dragdata.tax_catalog import build_catalog


SCHEMA_PATH = (
    Path(__file__).resolve().parents[1]
    / "src"
    / "dragdata"
    / "schemas"
    / "okf-bundle-0.3.0.schema.json"
)


def _schema():
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema, format_checker=FormatChecker())


def test_okf_v03_schema_accepts_exported_synthetic_bundle():
    kg, _ = build_catalog()
    bundle = build_bundle(kg, bundle_id="schema-contract-test")
    errors = list(_schema().iter_errors(bundle))
    assert errors == []


def test_okf_v03_schema_rejects_unknown_top_level_fields():
    kg, _ = build_catalog()
    bundle = build_bundle(kg, bundle_id="schema-extra-field-test")
    bundle["unexpected"] = "not part of the contract"
    errors = list(_schema().iter_errors(bundle))
    assert any(error.validator == "additionalProperties" and "unexpected" in error.message for error in errors)


def test_okf_v03_schema_rejects_boolean_tax_year():
    kg, _ = build_catalog()
    bundle = build_bundle(kg, bundle_id="schema-bool-year-test")
    bundle["nodes"][0]["tax_year"] = True
    errors = list(_schema().iter_errors(bundle))
    assert any(error.validator == "type" and list(error.path)[-1:] == ["tax_year"] for error in errors)


def test_okf_v03_schema_rejects_included_source_documents():
    kg, _ = build_catalog()
    bundle = build_bundle(kg, bundle_id="schema-privacy-test")
    bundle["manifest"]["source_documents_included"] = True
    errors = list(_schema().iter_errors(bundle))
    assert any(list(error.path) == ["manifest", "source_documents_included"] for error in errors)

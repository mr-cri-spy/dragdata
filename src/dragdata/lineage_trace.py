"""Source-to-output trace for one calculated field of one calculation run.

Walks a ``run_case`` result backwards: output field -> calculation run (rule
version, formula, IRS source) -> its inputs, recursing through intermediate
outputs -> source field -> the synthetic documents and amounts that supplied
it. Fails closed:

* unknown output field                       -> ``KeyError``
* document amounts that do not add up to the
  value the engine used                      -> ``ValueError``
* a leaf with no evidence                    -> trace ``BLOCKED``, value ``None``
* a leaf provided without document ids       -> trace ``UNSUPPORTED``

A trace is ``SUPPORTED`` only when every leaf is backed by a registered
document or explicitly declared not applicable. Missing values are never
turned into zero.

Not modelled (documented gaps): separate normalized-fact nodes between
evidence and calculation, and a return-package node above output fields.
"""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from .tax_catalog import build_catalog
from .temporal_kg import TemporalKnowledgeGraph

SUPPORTED, UNSUPPORTED, BLOCKED = "SUPPORTED", "UNSUPPORTED", "BLOCKED"
_RANK = {SUPPORTED: 0, UNSUPPORTED: 1, BLOCKED: 2}


def trace_output(result: dict[str, Any], case: dict[str, Any], output_field: str,
                 kg: TemporalKnowledgeGraph | None = None) -> dict[str, Any]:
    """Trace ``output_field`` of ``result``; pass the ``kg`` the run used if not the catalogue."""
    kg = kg or build_catalog()[0]
    snapshot = kg.snapshot(result["tax_year"], as_of=datetime.fromisoformat(result["as_of"]))
    runs = {r["output_field"]: r for r in result["runs"]}
    if output_field not in runs:
        raise KeyError(f"{output_field!r} is not an output of this run")
    register = {e["node"]: e for e in result["evidence_register"]}
    sources = case.get("sources", {})
    leaves: list[dict[str, Any]] = []

    def leaf(field: str, used: str | None) -> dict[str, Any]:
        if field not in register and field in snapshot and snapshot.nodes[field].get("kind") == "TaxRule":
            # A rule parameter: supported by the IRS source of the version in force.
            data = snapshot.nodes[field]
            return {"field": field, "label": data["label"], "evidence_status": "RULE_PARAMETER",
                    "value_used": used, "version_id": data["version_id"],
                    "irs_source": data["source_reference"],
                    "verification_status": data["verification_status"],
                    "system_recorded_at": str(data["system_recorded_at"]),
                    "documents": [], "support": SUPPORTED}
        if field not in register:
            raise ValueError(f"Input {field!r} is neither a calculated output nor registered evidence")
        entry = register[field]
        state = entry["status"]
        node: dict[str, Any] = {"field": field, "label": entry["label"], "evidence_status": state,
                                "value_used": used, "documents": []}
        if state == "MISSING_EVIDENCE":
            node["support"] = BLOCKED
        elif state == "NOT_APPLICABLE":
            node["support"] = SUPPORTED
        else:
            ids = entry["document_ids"]
            supplied = sources.get(field)
            amounts = supplied if isinstance(supplied, list) else [supplied]
            if not ids:
                node["support"] = UNSUPPORTED
            elif len(ids) != len(amounts):
                raise ValueError(f"{field!r}: {len(ids)} document ids for {len(amounts)} amounts")
            else:
                node["documents"] = [{"document_id": d, "amount": str(Decimal(str(a)))}
                                     for d, a in zip(ids, amounts)]
                total = sum((Decimal(str(a)) for a in amounts), Decimal("0"))
                if used is None or Decimal(used) != total:
                    raise ValueError(f"{field!r}: documents total {total} but the run used {used}")
                node["support"] = SUPPORTED
        leaves.append(node)
        return node

    def walk(field: str, used: str | None, path: tuple[str, ...]) -> dict[str, Any]:
        if field in path:
            raise ValueError(f"Cycle in lineage: {' -> '.join(path + (field,))}")
        if field not in runs:
            return leaf(field, used)
        run = runs[field]
        inputs = [walk(name, value, path + (field,)) for name, value in sorted(run["inputs"].items())]
        support = max((i["support"] for i in inputs), key=_RANK.__getitem__, default=SUPPORTED)
        if run["status"] != "COMPUTED":
            support = BLOCKED
        return {"field": field, "printed_line": run["printed_line"], "value": run["value"],
                "run_status": run["status"], "calculation": run["calc_id"],
                "rule_version": run["rule_version"], "formula": run["formula"],
                "irs_source": run["source_reference"],
                "verification_status": run["verification_status"],
                "conditional": run["conditional"], "blocked_by": run["blocked_by"],
                "support": support, "inputs": inputs}

    tree = walk(output_field, runs[output_field]["value"], ())
    return {
        "output_field": output_field,
        "tax_year": result["tax_year"],
        "as_of": result["as_of"],
        "knowledge_fingerprint": result["knowledge_fingerprint"],
        "value": tree["value"],
        "support": tree["support"],
        "documents": sorted({d["document_id"] for n in leaves for d in n["documents"]}),
        "blocked_by": sorted({n["field"] for n in leaves if n["support"] == BLOCKED}),
        "unsupported": sorted({n["field"] for n in leaves if n["support"] == UNSUPPORTED}),
        "trace": tree,
    }

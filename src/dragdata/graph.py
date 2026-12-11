"""In-memory graph models, explainability traversal and the sanitised 2025 package map."""
from datetime import UTC, datetime
from typing import Any

import networkx as nx

from .domain import RuleVersion


class TaxKnowledgeGraph:
    def __init__(self) -> None:
        self._graph = nx.DiGraph()

    @property
    def graph(self) -> nx.DiGraph:
        return self._graph

    def add_node(self, node_id: str, **attributes: Any) -> None:
        if "kind" not in attributes:
            raise ValueError("Every graph node must declare a kind")
        self._graph.add_node(node_id, **attributes)

    def add_edge(self, source: str, target: str, relationship: str, **attributes: Any) -> None:
        self._graph.add_edge(source, target, relationship=relationship, **attributes)

    def as_dict(self) -> dict[str, Any]:
        return {
            "nodes": [{"id": n, **a} for n, a in self._graph.nodes(data=True)],
            "edges": [{"source": s, "target": t, **a} for s, t, a in self._graph.edges(data=True)]
        }

    def explain(self, node_id: str) -> dict[str, Any]:
        if node_id not in self._graph:
            raise KeyError(node_id)
        visited: set[str] = set()
        ordered: list[str] = []

        def walk(current: str) -> None:
            if current in visited:
                return
            visited.add(current)
            for parent in self._graph.predecessors(current):
                walk(parent)
            ordered.append(current)

        walk(node_id)
        subgraph = self._graph.subgraph(ordered)
        return {
            "target": node_id,
            "nodes": [{"id": n, **self._graph.nodes[n]} for n in ordered],
            "edges": [{"source": s, "target": t, **a} for s, t, a in subgraph.edges(data=True)]
        }


def build_demo_graph(
    tax_year: int,
    rule: RuleVersion,
    inputs: list[dict[str, Any]],
    total: float,
    as_of: datetime | None = None,
) -> TaxKnowledgeGraph:
    """Build one traceable execution with separate rule, formula and run nodes."""
    graph = TaxKnowledgeGraph()
    instant = as_of or datetime.now(UTC)
    concept_id = f"concept:wage-income:{tax_year}"
    formula_id = f"calculation:wage-aggregation:{tax_year}"
    run_id = f"calculation-run:wage-aggregation:{tax_year}:synthetic-demo"
    output_id = f"output:1040-line-1a:{tax_year}"
    rule_id = f"rule:wage-aggregation:{rule.version_id}"

    graph.add_node(concept_id, kind="TaxConcept", label="Wage income", tax_year=tax_year)
    for index, item in enumerate(inputs, start=1):
        field_id = f"synthetic:w2-{index}:box-1:{tax_year}"
        graph.add_node(
            field_id, kind="SourceField", label=f"Synthetic W-2 {index}, box 1",
            value=item["amount"], currency="USD", tax_year=tax_year,
            source_document=item["document_id"], privacy="synthetic"
        )
        graph.add_edge(field_id, run_id, "CONSUMED_BY")

    graph.add_node(
        rule_id, kind="RuleVersion", label=f"Demo mapping rule {rule.version_id}",
        tax_year=tax_year, status="approved_for_demo_only",
        authority_level=rule.authority_level, source_uri=rule.source_uri,
        valid_from=rule.temporal.valid_from.isoformat(),
        valid_to=rule.temporal.valid_to.isoformat() if rule.temporal.valid_to else None,
        recorded_at=rule.temporal.recorded_at.isoformat(),
        superseded_at=rule.temporal.superseded_at.isoformat() if rule.temporal.superseded_at else None
    )
    graph.add_node(
        formula_id, kind="Calculation", label="Wage aggregation formula",
        operation=rule.operation, input_concepts=list(rule.input_concepts),
        output_concept=rule.output_concept, tax_year=tax_year
    )
    graph.add_node(
        run_id, kind="CalculationRun", label="Synthetic wage aggregation execution",
        result=total, currency="USD", tax_year=tax_year,
        executed_at=datetime.now(UTC).isoformat(), as_of=instant.isoformat(),
        reproducible=True, status="demo_only"
    )
    graph.add_edge(formula_id, run_id, "INSTANTIATED_AS")
    graph.add_edge(rule_id, run_id, "EXECUTED_UNDER")
    graph.add_edge(run_id, concept_id, "PRODUCES")
    graph.add_node(
        output_id, kind="OutputField",
        label=f"Form 1040 ({tax_year}), line 1a — demonstration",
        value=total, currency="USD", tax_year=tax_year, privacy="synthetic"
    )
    graph.add_edge(concept_id, output_id, "MAPS_TO")
    return graph


def build_2025_package_map() -> TaxKnowledgeGraph:
    """Build a sanitised, candidate dependency map for the supplied 2025 package.

    The map records document categories and research paths, not taxpayer values.
    Edges are labelled candidate/conditional until reconciled field by field.
    """
    year = 2025
    graph = TaxKnowledgeGraph()
    package_id = "package:sample:2025"
    graph.add_node(
        package_id, kind="Package", label="Sanitised 2025 sample package",
        tax_year=year, input_document_count=17, output_document_count=18,
        privacy="no_taxpayer_data"
    )

    source_docs = [
        ("input:w2:1", "W-2 document 1", "W-2"),
        ("input:w2:2", "W-2 document 2", "W-2"),
        ("input:1099b:1", "1099-B document 1", "1099-B"),
        ("input:1099b:2", "1099-B document 2", "1099-B"),
        ("input:1099int:1", "1099-INT document", "1099-INT"),
        ("input:1099div:1", "1099-DIV document", "1099-DIV"),
        ("input:k1:1", "Partnership K-1 document 1", "Schedule K-1"),
        ("input:k1:2", "Partnership K-1 document 2", "Schedule K-1"),
        ("input:1098:1", "Mortgage interest statement", "Form 1098"),
        ("input:5498sa:1", "HSA information statement", "Form 5498-SA"),
        ("input:property-tax:1", "Property tax statement", "Property tax evidence"),
        ("input:charity:1", "Charitable contribution evidence 1", "Charitable evidence"),
        ("input:charity:2", "Charitable contribution evidence 2", "Charitable evidence"),
        ("input:medical:1", "Medical expense evidence 1", "Medical evidence"),
        ("input:medical:2", "Medical expense evidence 2", "Medical evidence"),
        ("input:medical:3", "Medical expense evidence 3", "Medical evidence"),
        ("input:medical:4", "Medical expense evidence 4", "Medical evidence"),
    ]
    for node_id, label, form_type in source_docs:
        graph.add_node(
            node_id, kind="SourceDocument", label=label, form_type=form_type,
            tax_year=year, package_role="FROM_Account", privacy="document_category_only"
        )
        graph.add_edge(node_id, package_id, "BELONGS_TO")

    output_docs = [
        ("output:form1040:2025", "Form 1040"),
        ("output:form1040v:2025", "Form 1040-V"),
        ("output:schedule1:2025", "Schedule 1"),
        ("output:schedule2:2025", "Schedule 2"),
        ("output:schedulea:2025", "Schedule A"),
        ("output:scheduleb:2025", "Schedule B"),
        ("output:scheduled:2025", "Schedule D"),
        ("output:schedulee:2025", "Schedule E"),
        ("output:schedulese:2025", "Schedule SE"),
        ("output:form2441:2025", "Form 2441"),
        ("output:form8582:2025", "Form 8582"),
        ("output:form8867:2025", "Form 8867"),
        ("output:form8889:2025", "Form 8889"),
        ("output:form8949:2025", "Form 8949"),
        ("output:form8959:2025", "Form 8959"),
        ("output:form8960:2025", "Form 8960"),
        ("output:form8995:2025", "Form 8995"),
        ("output:schedule8812:2025", "Schedule 8812"),
    ]
    output_ids = {label: node_id for node_id, label in output_docs}
    for node_id, label in output_docs:
        graph.add_node(
            node_id, kind="OutputForm", label=label, tax_year=year,
            package_role="TO_Account", mapping_status="candidate_or_conditional"
        )
        graph.add_edge(node_id, package_id, "BELONGS_TO")

    concepts = [
        ("concept:wage-income", "Wage income"),
        ("concept:federal-withholding", "Federal income tax withheld"),
        ("concept:medicare-wages", "Medicare wages and tips"),
        ("concept:taxable-interest", "Taxable interest"),
        ("concept:ordinary-dividends", "Ordinary dividends"),
        ("concept:qualified-dividends", "Qualified dividends"),
        ("concept:capital-gain-loss", "Capital gain or loss"),
        ("concept:partnership-items", "Partnership income, loss, deduction and credit items"),
        ("concept:qbi", "Qualified business income items"),
        ("concept:hsa-items", "HSA contributions and distributions"),
        ("concept:itemized-expenses", "Potential itemized expenses"),
        ("concept:medical-expenses", "Potential qualified medical expenses"),
        ("concept:net-investment-income", "Potential net investment income"),
        ("concept:care-credit", "Child and dependent care credit facts"),
        ("concept:dependent-credit", "Dependent and child tax credit facts"),
        ("concept:preparer-due-diligence", "Preparer due-diligence evidence"),
    ]
    for node_id, label in concepts:
        graph.add_node(node_id, kind="TaxConcept", label=label, tax_year=year)

    def edge(source: str, target: str, relationship: str, status: str = "candidate", note: str = "") -> None:
        graph.add_edge(
            source, target, relationship=relationship,
            evidence_status=status, note=note
        )

    # Source documents to stable tax concepts.
    for doc in ("input:w2:1", "input:w2:2"):
        edge(doc, "concept:wage-income", "SUPPORTS_CONCEPT", "candidate", "W-2 box 1 mapping to be reconciled.")
        edge(doc, "concept:federal-withholding", "SUPPORTS_CONCEPT", "candidate", "W-2 federal withholding field.")
        edge(doc, "concept:medicare-wages", "SUPPORTS_CONCEPT", "candidate", "Use Medicare wages, not box 1 wages, for Form 8959.")
    for doc in ("input:1099b:1", "input:1099b:2"):
        edge(doc, "concept:capital-gain-loss", "SUPPORTS_CONCEPT", "irs_instructions_reviewed", "Transaction-level holding period, basis and adjustment review is required.")
    edge("input:1099int:1", "concept:taxable-interest", "SUPPORTS_CONCEPT", "irs_instructions_reviewed")
    edge("input:1099div:1", "concept:ordinary-dividends", "SUPPORTS_CONCEPT", "candidate")
    edge("input:1099div:1", "concept:qualified-dividends", "SUPPORTS_CONCEPT", "candidate")
    for doc in ("input:k1:1", "input:k1:2"):
        edge(doc, "concept:partnership-items", "SUPPORTS_CONCEPT", "irs_instructions_reviewed", "Map by K-1 box and code; apply basis, at-risk and passive limitations.")
        edge(doc, "concept:qbi", "MAY_SUPPORT_CONCEPT", "conditional", "K-1 QBI statements require taxpayer-level eligibility review.")
    edge("input:5498sa:1", "concept:hsa-items", "SUPPORTS_CONCEPT", "candidate", "5498-SA is not sufficient by itself to determine all HSA tax treatment.")
    for doc in ("input:1098:1", "input:property-tax:1", "input:charity:1", "input:charity:2"):
        edge(doc, "concept:itemized-expenses", "MAY_SUPPORT_CONCEPT", "conditional", "Eligibility, limits and itemization choice must be checked.")
    for doc in ("input:medical:1", "input:medical:2", "input:medical:3", "input:medical:4"):
        edge(doc, "concept:medical-expenses", "MAY_SUPPORT_CONCEPT", "conditional", "Verify qualified expense, reimbursement and HSA use.")

    # Form and schedule paths.
    edge("concept:capital-gain-loss", output_ids["Form 8949"], "REPORTED_THROUGH", "irs_instructions_reviewed")
    edge(output_ids["Form 8949"], output_ids["Schedule D"], "TOTALS_FLOW_TO", "irs_instructions_reviewed")
    edge(output_ids["Schedule D"], output_ids["Form 1040"], "REPORTS_ON", "irs_instructions_reviewed")
    edge("concept:taxable-interest", output_ids["Schedule B"], "MAY_REPORT_ON", "conditional", "Schedule B filing conditions must be checked.")
    edge("concept:taxable-interest", output_ids["Form 1040"], "REPORTS_ON", "irs_instructions_reviewed", "Taxable interest is reported on Form 1040 line 2b; Schedule B applies when required.")
    edge("concept:ordinary-dividends", output_ids["Schedule B"], "MAY_REPORT_ON", "conditional")
    edge("concept:ordinary-dividends", output_ids["Form 1040"], "REPORTS_ON", "candidate")
    edge("concept:qualified-dividends", output_ids["Form 1040"], "REPORTS_ON", "candidate")
    edge("concept:wage-income", output_ids["Form 1040"], "REPORTS_ON", "candidate", "Reconcile W-2 box 1 values to the year-specific line.")
    edge("concept:federal-withholding", output_ids["Form 1040"], "REPORTS_ON", "candidate")
    edge("concept:partnership-items", output_ids["Schedule E"], "MAY_REPORT_ON", "irs_instructions_reviewed", "K-1 box 1 reporting depends on material participation and limitations.")
    edge("concept:partnership-items", output_ids["Form 8582"], "MAY_REQUIRE_LIMITATION", "conditional", "Passive losses and prior-year carryforwards require activity-level analysis.")
    edge("concept:partnership-items", output_ids["Schedule SE"], "MAY_REPORT_ON", "conditional", "Only applicable K-1 self-employment earnings and facts.")
    edge("concept:qbi", output_ids["Form 8995"], "MAY_REPORT_ON", "conditional", "QBI items are not automatically eligible; taxpayer-level determinations apply.")
    edge(output_ids["Schedule E"], output_ids["Schedule 1"], "MAY_FLOW_TO", "candidate")
    edge(output_ids["Schedule SE"], output_ids["Schedule 2"], "MAY_FLOW_TO", "candidate")
    edge(output_ids["Schedule SE"], output_ids["Schedule 1"], "MAY_FLOW_TO", "candidate", "Potential deductible half of self-employment tax.")
    edge(output_ids["Form 8995"], output_ids["Form 1040"], "MAY_FLOW_TO", "candidate")
    edge("concept:hsa-items", output_ids["Form 8889"], "REQUIRES_FORM", "irs_instructions_reviewed")
    edge(output_ids["Form 8889"], output_ids["Schedule 1"], "MAY_FLOW_TO", "irs_instructions_reviewed")
    edge(output_ids["Form 8889"], output_ids["Schedule 2"], "MAY_FLOW_TO", "conditional", "Additional tax applies only in relevant circumstances.")
    edge("concept:itemized-expenses", output_ids["Schedule A"], "MAY_REPORT_ON", "conditional")
    edge("concept:medical-expenses", output_ids["Schedule A"], "MAY_REPORT_ON", "irs_instructions_reviewed", "Qualified unreimbursed expenses above the 7.5% AGI floor; avoid HSA double counting.")
    edge(output_ids["Schedule A"], output_ids["Form 1040"], "REPORTS_ON", "candidate")
    edge(output_ids["Schedule B"], output_ids["Form 1040"], "REPORTS_ON", "candidate")
    edge(output_ids["Schedule 1"], output_ids["Form 1040"], "REPORTS_ON", "candidate")
    edge(output_ids["Schedule 2"], output_ids["Form 1040"], "REPORTS_ON", "candidate")
    edge("concept:medicare-wages", output_ids["Form 8959"], "MAY_REQUIRE_CALCULATION", "irs_instructions_reviewed", "Filing-status threshold and Medicare wages/self-employment income determine applicability.")
    edge(output_ids["Form 8959"], output_ids["Schedule 2"], "TAX_FLOWS_TO", "irs_instructions_reviewed")
    edge(output_ids["Form 8959"], output_ids["Form 1040"], "WITHHOLDING_RECONCILIATION", "irs_instructions_reviewed")
    for concept in ("concept:taxable-interest", "concept:ordinary-dividends", "concept:capital-gain-loss", "concept:partnership-items"):
        edge(concept, output_ids["Form 8960"], "MAY_ENTER_NET_INVESTMENT_INCOME", "conditional", "Income category and trade/business exceptions must be tested.")
    edge(output_ids["Form 8960"], output_ids["Schedule 2"], "TAX_FLOWS_TO", "irs_instructions_reviewed")
    edge(output_ids["Form 1040"], output_ids["Form 1040-V"], "MAY_REQUIRE_PAYMENT_VOUCHER", "conditional", "Only when a balance due and payment by voucher apply.")

    # Required facts not represented by the listed source documents.
    evidence = [
        ("evidence:care-facts", "Care expenses and qualifying-person facts"),
        ("evidence:dependent-facts", "Dependent eligibility and residency facts"),
        ("evidence:preparer-review", "Paid preparer due-diligence record"),
    ]
    for node_id, label in evidence:
        graph.add_node(node_id, kind="EvidenceNeeded", label=label, tax_year=year, status="not_in_inventory")
    edge("concept:care-credit", "evidence:care-facts", "REQUIRES_EVIDENCE", "missing_from_inventory")
    edge("evidence:care-facts", output_ids["Form 2441"], "MAY_SUPPORT_FORM", "conditional")
    edge("concept:dependent-credit", "evidence:dependent-facts", "REQUIRES_EVIDENCE", "missing_from_inventory")
    edge("evidence:dependent-facts", output_ids["Schedule 8812"], "MAY_SUPPORT_FORM", "conditional")
    edge("concept:preparer-due-diligence", "evidence:preparer-review", "REQUIRES_EVIDENCE", "missing_from_inventory")
    edge("evidence:preparer-review", output_ids["Form 8867"], "SUPPORTS_COMPLIANCE_FORM", "conditional")
    edge(output_ids["Form 2441"], output_ids["Form 1040"], "CREDIT_REPORTING_PATH", "candidate")
    edge(output_ids["Schedule 8812"], output_ids["Form 1040"], "CREDIT_REPORTING_PATH", "candidate")

    # Official source references reviewed during the initial research pass.
    references = [
        ("rule:1040-instructions-2025", "2025 Instructions for Form 1040", "https://www.irs.gov/instructions/i1040gi"),
        ("rule:8949-instructions-2025", "2025 Instructions for Form 8949", "https://www.irs.gov/instructions/i8949"),
        ("rule:schedule-d-instructions-2025", "2025 Instructions for Schedule D", "https://www.irs.gov/instructions/i1040sd"),
        ("rule:k1-partner-instructions-2025", "2025 Partner's Instructions for Schedule K-1", "https://www.irs.gov/instructions/i1065sk1"),
        ("rule:8582-instructions-2025", "2025 Instructions for Form 8582", "https://www.irs.gov/instructions/i8582"),
        ("rule:8889-instructions-2025", "2025 Instructions for Form 8889", "https://www.irs.gov/instructions/i8889"),
        ("rule:schedule-a-instructions-2025", "2025 Instructions for Schedule A", "https://www.irs.gov/instructions/i1040sca"),
        ("rule:8959-instructions-2025", "2025 Instructions for Form 8959", "https://www.irs.gov/instructions/i8959"),
        ("rule:8960-instructions-2025", "2025 Instructions for Form 8960", "https://www.irs.gov/instructions/i8960"),
        ("rule:8995-instructions-2025", "2025 Instructions for Form 8995", "https://www.irs.gov/instructions/i8995"),
        ("rule:schedule-b-instructions-2025", "2025 Instructions for Schedule B", "https://www.irs.gov/pub/irs-prior/i1040sb--2025.pdf"),
    ]
    for node_id, label, uri in references:
        graph.add_node(
            node_id, kind="RuleReference", label=label, tax_year=year,
            source_uri=uri, status="source_reviewed_not_yet_encoded"
        )
    for rule_id, target in [
        ("rule:1040-instructions-2025", output_ids["Form 1040"]),
        ("rule:8949-instructions-2025", output_ids["Form 8949"]),
        ("rule:schedule-d-instructions-2025", output_ids["Schedule D"]),
        ("rule:k1-partner-instructions-2025", output_ids["Schedule E"]),
        ("rule:8582-instructions-2025", output_ids["Form 8582"]),
        ("rule:8889-instructions-2025", output_ids["Form 8889"]),
        ("rule:schedule-a-instructions-2025", output_ids["Schedule A"]),
        ("rule:8959-instructions-2025", output_ids["Form 8959"]),
        ("rule:8960-instructions-2025", output_ids["Form 8960"]),
        ("rule:8995-instructions-2025", output_ids["Form 8995"]),
        ("rule:schedule-b-instructions-2025", output_ids["Schedule B"]),
    ]:
        edge(rule_id, target, "INSTRUCTION_FOR", "official_irs_source_reviewed")

    return graph

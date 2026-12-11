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

    @staticmethod
    def _active_at(
        attributes: dict[str, Any],
        valid_on: Any,
        known_at: datetime,
    ) -> bool:
        """Return whether a temporally-scoped assertion is active for both clocks.

        Missing temporal fields mean the assertion is timeless in this in-memory
        prototype. ISO-8601 strings are used in graph payloads so they remain
        JSON serializable.
        """
        valid_from = attributes.get("valid_from")
        valid_to = attributes.get("valid_to")
        recorded_at = attributes.get("recorded_at")
        superseded_at = attributes.get("superseded_at")

        if valid_from and valid_on < datetime.fromisoformat(valid_from).date():
            return False
        if valid_to and valid_on > datetime.fromisoformat(valid_to).date():
            return False
        if recorded_at:
            recorded = datetime.fromisoformat(recorded_at)
            if recorded.tzinfo is None:
                raise ValueError("recorded_at must include a timezone")
            if recorded > known_at:
                return False
        if superseded_at:
            superseded = datetime.fromisoformat(superseded_at)
            if superseded.tzinfo is None:
                raise ValueError("superseded_at must include a timezone")
            if known_at >= superseded:
                return False
        return True

    def temporal_snapshot(self, valid_on: Any, known_at: datetime) -> "TaxKnowledgeGraph":
        """Return a copy containing assertions valid on a domain date and known
        to the system at a specified, timezone-aware instant.

        Nodes and relationships are filtered independently. This is essential
        for reconstructing historical knowledge without treating ingestion time
        as tax-law validity time.
        """
        if known_at.tzinfo is None:
            raise ValueError("known_at must be timezone-aware")
        snapshot = TaxKnowledgeGraph()
        for node_id, attributes in self._graph.nodes(data=True):
            if self._active_at(attributes, valid_on, known_at):
                snapshot.add_node(node_id, **dict(attributes))
        for source, target, attributes in self._graph.edges(data=True):
            if (
                source in snapshot.graph
                and target in snapshot.graph
                and self._active_at(attributes, valid_on, known_at)
            ):
                snapshot.add_edge(source, target, attributes["relationship"],
                                  **{k: v for k, v in attributes.items()
                                     if k != "relationship"})
        return snapshot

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
    """Build a sanitised candidate dependency map for the supplied 2025 package.

    The map records document categories and year-specific field identities, not
    taxpayer values. Edges are candidate/conditional until reconciled field by field.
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
        ("concept:medicare-tax-withheld", "Medicare tax withheld from W-2 box 6"),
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
        edge(doc, "concept:federal-withholding", "SUPPORTS_CONCEPT", "candidate", "W-2 box 2 federal withholding.")
        edge(doc, "concept:medicare-wages", "SUPPORTS_CONCEPT", "candidate", "Use Medicare wages, not box 1 wages, for Form 8959.")
        edge(doc, "concept:medicare-tax-withheld", "SUPPORTS_CONCEPT", "candidate", "W-2 box 6 is reconciled on Form 8959 Part V.")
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

    # Output form dependencies.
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
    edge(output_ids["Form 8582"], output_ids["Schedule E"], "ALLOWABLE_PASSIVE_AMOUNT_FEEDS", "conditional", "Only the allowed passive amount flows through.")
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

    # Evidence not represented by the listed source documents.
    evidence = [
        ("evidence:care-facts", "Care expenses and qualifying-person facts"),
        ("evidence:dependent-facts", "Dependent eligibility and residency facts"),
        ("evidence:preparer-review", "Paid preparer due-diligence record"),
        ("evidence:hsa-distribution", "HSA distribution statement (Form 1099-SA), if distributions occurred"),
    ]
    for node_id, label in evidence:
        graph.add_node(node_id, kind="EvidenceNeeded", label=label, tax_year=year, status="not_in_inventory")
    edge("concept:care-credit", "evidence:care-facts", "REQUIRES_EVIDENCE", "missing_from_inventory")
    edge("evidence:care-facts", output_ids["Form 2441"], "MAY_SUPPORT_FORM", "conditional")
    edge("concept:dependent-credit", "evidence:dependent-facts", "REQUIRES_EVIDENCE", "missing_from_inventory")
    edge("evidence:dependent-facts", output_ids["Schedule 8812"], "MAY_SUPPORT_FORM", "conditional")
    edge("concept:preparer-due-diligence", "evidence:preparer-review", "REQUIRES_EVIDENCE", "missing_from_inventory")
    edge("evidence:preparer-review", output_ids["Form 8867"], "SUPPORTS_COMPLIANCE_FORM", "conditional")
    edge("evidence:hsa-distribution", output_ids["Form 8889"], "MAY_SUPPORT_FORM", "conditional")
    edge(output_ids["Form 2441"], output_ids["Form 1040"], "CREDIT_REPORTING_PATH", "candidate")
    edge(output_ids["Schedule 8812"], output_ids["Form 1040"], "CREDIT_REPORTING_PATH", "candidate")

    # Year-specific field versions. These identities are separate from the
    # stable tax concepts and are grounded in the 2025 printed forms.
    def add_field(
        form_label: str,
        form_slug: str,
        line: str,
        printed_label: str,
        concept_id: str | None = None,
        status: str = "irs_form_field_reviewed",
    ) -> str:
        field_id = f"field:{form_slug}:2025:{line.lower()}"
        form_id = output_ids[form_label]
        graph.add_node(
            field_id, kind="FieldVersion",
            label=f"{form_label} line {line}: {printed_label}",
            form_id=form_id, form_version_id=f"{form_slug}-2025",
            field_identifier=line, printed_label=printed_label,
            tax_year=year, mapping_status=status,
            valid_from="2025-01-01", valid_to="2025-12-31"
        )
        graph.add_edge(form_id, field_id, "CONTAINS_FIELD")
        if concept_id:
            edge(concept_id, field_id, "POPULATES_FIELD", "candidate")
        return field_id

    fields: dict[str, str] = {}
    def f(key: str, form: str, slug: str, line: str, label: str, concept: str | None = None) -> str:
        fields[key] = add_field(form, slug, line, label, concept)
        return fields[key]

    f("1040_1a", "Form 1040", "form1040", "1a", "W-2 wages", "concept:wage-income")
    f("1040_2b", "Form 1040", "form1040", "2b", "Taxable interest", "concept:taxable-interest")
    f("1040_3a", "Form 1040", "form1040", "3a", "Qualified dividends", "concept:qualified-dividends")
    f("1040_3b", "Form 1040", "form1040", "3b", "Ordinary dividends", "concept:ordinary-dividends")
    f("1040_7a", "Form 1040", "form1040", "7a", "Capital gain or loss", "concept:capital-gain-loss")
    f("1040_8", "Form 1040", "form1040", "8", "Additional income from Schedule 1")
    f("1040_9", "Form 1040", "form1040", "9", "Total income")
    f("1040_10", "Form 1040", "form1040", "10", "Adjustments to income from Schedule 1")
    f("1040_11a", "Form 1040", "form1040", "11a", "Adjusted gross income")
    f("1040_11b", "Form 1040", "form1040", "11b", "Amount from line 11a")
    f("1040_12e", "Form 1040", "form1040", "12e", "Standard or itemized deductions")
    f("1040_13a", "Form 1040", "form1040", "13a", "Qualified business income deduction", "concept:qbi")
    f("1040_19", "Form 1040", "form1040", "19", "Child tax credit or credit for other dependents")
    f("1040_23", "Form 1040", "form1040", "23", "Other taxes from Schedule 2")
    f("1040_24", "Form 1040", "form1040", "24", "Total tax")
    f("1040_25a", "Form 1040", "form1040", "25a", "Federal income tax withheld from W-2", "concept:federal-withholding")
    f("1040_25c", "Form 1040", "form1040", "25c", "Federal income tax withheld from other forms")
    f("1040_28", "Form 1040", "form1040", "28", "Additional child tax credit")
    f("s1_5", "Schedule 1", "schedule1", "5", "Rents, royalties, partnerships, S corporations, trusts, etc.", "concept:partnership-items")
    f("s1_8f", "Schedule 1", "schedule1", "8f", "Income from Form 8889")
    f("s1_10", "Schedule 1", "schedule1", "10", "Additional income")
    f("s1_13", "Schedule 1", "schedule1", "13", "Health savings account deduction", "concept:hsa-items")
    f("s1_15", "Schedule 1", "schedule1", "15", "Deductible part of self-employment tax")
    f("s1_26", "Schedule 1", "schedule1", "26", "Total adjustments to income")
    f("s2_4", "Schedule 2", "schedule2", "4", "Self-employment tax")
    f("s2_11", "Schedule 2", "schedule2", "11", "Additional Medicare Tax")
    f("s2_12", "Schedule 2", "schedule2", "12", "Net investment income tax")
    f("s2_17c", "Schedule 2", "schedule2", "17c", "Additional tax on HSA distributions")
    f("s2_21", "Schedule 2", "schedule2", "21", "Total other taxes")
    f("a_1", "Schedule A", "schedulea", "1", "Medical and dental expenses", "concept:medical-expenses")
    f("a_2", "Schedule A", "schedulea", "2", "Adjusted gross income from Form 1040 line 11b")
    f("a_3", "Schedule A", "schedulea", "3", "7.5 percent of adjusted gross income")
    f("a_4", "Schedule A", "schedulea", "4", "Medical and dental expense deduction")
    f("a_5b", "Schedule A", "schedulea", "5b", "State and local real estate taxes", "concept:itemized-expenses")
    f("a_8a", "Schedule A", "schedulea", "8a", "Home mortgage interest reported on Form 1098", "concept:itemized-expenses")
    f("a_11", "Schedule A", "schedulea", "11", "Gifts by cash or check", "concept:itemized-expenses")
    f("a_12", "Schedule A", "schedulea", "12", "Gifts other than cash or check", "concept:itemized-expenses")
    f("a_17", "Schedule A", "schedulea", "17", "Total itemized deductions")
    f("b_4", "Schedule B", "scheduleb", "4", "Total taxable interest", "concept:taxable-interest")
    f("b_6", "Schedule B", "scheduleb", "6", "Total ordinary dividends", "concept:ordinary-dividends")
    f("d_16", "Schedule D", "scheduled", "16", "Net capital gain or loss", "concept:capital-gain-loss")
    f("8889_13", "Form 8889", "form8889", "13", "HSA deduction", "concept:hsa-items")
    f("8889_16", "Form 8889", "form8889", "16", "Taxable HSA distributions")
    f("8889_17b", "Form 8889", "form8889", "17b", "Additional 20 percent tax")
    f("8959_1", "Form 8959", "form8959", "1", "Medicare wages and tips from W-2 box 5", "concept:medicare-wages")
    f("8959_7", "Form 8959", "form8959", "7", "Additional Medicare Tax on Medicare wages")
    f("8959_8", "Form 8959", "form8959", "8", "Self-employment income from Schedule SE")
    f("8959_13", "Form 8959", "form8959", "13", "Additional Medicare Tax on self-employment income")
    f("8959_17", "Form 8959", "form8959", "17", "Additional Medicare Tax on RRTA compensation")
    f("8959_18", "Form 8959", "form8959", "18", "Total Additional Medicare Tax")
    f("8959_19", "Form 8959", "form8959", "19", "Medicare tax withheld from W-2 box 6", "concept:medicare-tax-withheld")
    f("8959_20", "Form 8959", "form8959", "20", "Medicare wages from line 1")
    f("8959_21", "Form 8959", "form8959", "21", "Regular Medicare tax withholding")
    f("8959_22", "Form 8959", "form8959", "22", "Additional Medicare Tax withholding on wages")
    f("8959_23", "Form 8959", "form8959", "23", "Additional Medicare Tax withholding on RRTA compensation")
    f("8959_24", "Form 8959", "form8959", "24", "Total Additional Medicare Tax withheld")
    f("8960_17", "Form 8960", "form8960", "17", "Net investment income tax")
    f("8995_15", "Form 8995", "form8995", "15", "Qualified business income deduction", "concept:qbi")

    # Field-to-field calculation and form-transfer relationships.
    edge(fields["b_4"], fields["1040_2b"], "FEEDS_FIELD", "irs_form_field_reviewed")
    edge(fields["b_6"], fields["1040_3b"], "FEEDS_FIELD", "irs_form_field_reviewed")
    edge(fields["d_16"], fields["1040_7a"], "FEEDS_FIELD", "irs_form_field_reviewed")
    edge(fields["s1_10"], fields["1040_8"], "FEEDS_FIELD", "irs_form_field_reviewed")
    edge(fields["s1_26"], fields["1040_10"], "FEEDS_FIELD", "irs_form_field_reviewed")
    edge(fields["s1_5"], fields["s1_10"], "CONTRIBUTES_TO_TOTAL", "irs_form_field_reviewed")
    edge(fields["8889_13"], fields["s1_13"], "FEEDS_FIELD", "irs_instructions_reviewed")
    edge(fields["8889_16"], fields["s1_8f"], "FEEDS_FIELD", "irs_instructions_reviewed")
    edge(fields["8889_17b"], fields["s2_17c"], "FEEDS_FIELD", "irs_instructions_reviewed")
    edge(fields["s1_13"], fields["s1_26"], "CONTRIBUTES_TO_TOTAL", "irs_form_field_reviewed")
    edge(fields["s1_15"], fields["s1_26"], "CONTRIBUTES_TO_TOTAL", "irs_form_field_reviewed")
    edge(fields["s1_8f"], fields["s1_10"], "CONTRIBUTES_TO_TOTAL", "irs_form_field_reviewed")
    edge(fields["8959_1"], fields["8959_7"], "INPUT_TO_CALCULATION", "irs_instructions_reviewed")
    edge(fields["8959_8"], fields["8959_13"], "INPUT_TO_CALCULATION", "irs_instructions_reviewed")
    edge(fields["8959_7"], fields["8959_18"], "CONTRIBUTES_TO_TOTAL", "irs_instructions_reviewed")
    edge(fields["8959_13"], fields["8959_18"], "CONTRIBUTES_TO_TOTAL", "irs_instructions_reviewed")
    edge(fields["8959_17"], fields["8959_18"], "CONTRIBUTES_TO_TOTAL", "conditional")
    edge(fields["8959_18"], fields["s2_11"], "FEEDS_FIELD", "irs_instructions_reviewed")
    edge(fields["8959_1"], fields["8959_20"], "COPIED_TO", "irs_instructions_reviewed")
    edge(fields["8959_20"], fields["8959_21"], "MULTIPLIED_BY_1_45_PERCENT", "irs_instructions_reviewed")
    edge(fields["8959_19"], fields["8959_22"], "INPUT_TO_CALCULATION", "irs_instructions_reviewed")
    edge(fields["8959_21"], fields["8959_22"], "SUBTRACTED_FROM", "irs_instructions_reviewed")
    edge(fields["8959_22"], fields["8959_24"], "CONTRIBUTES_TO_TOTAL", "irs_instructions_reviewed")
    edge(fields["8959_23"], fields["8959_24"], "CONTRIBUTES_TO_TOTAL", "conditional")
    edge(fields["8959_24"], fields["1040_25c"], "FEEDS_FIELD", "irs_instructions_reviewed")
    edge(output_ids["Schedule SE"], fields["s1_15"], "FEEDS_FIELD", "irs_instructions_reviewed")
    edge(output_ids["Schedule SE"], fields["s2_4"], "FEEDS_FIELD", "irs_instructions_reviewed")
    edge(output_ids["Schedule SE"], fields["8959_8"], "FEEDS_FIELD", "conditional")
    edge(output_ids["Schedule E"], fields["s1_5"], "FEEDS_FIELD", "irs_instructions_reviewed")
    edge(output_ids["Schedule 8812"], fields["1040_19"], "FEEDS_FIELD", "conditional")
    edge(output_ids["Schedule 8812"], fields["1040_28"], "FEEDS_FIELD", "conditional")
    edge(fields["8960_17"], fields["s2_12"], "FEEDS_FIELD", "irs_instructions_reviewed")
    edge(fields["s2_4"], fields["s2_21"], "CONTRIBUTES_TO_TOTAL", "irs_form_field_reviewed")
    edge(fields["s2_11"], fields["s2_21"], "CONTRIBUTES_TO_TOTAL", "irs_form_field_reviewed")
    edge(fields["s2_12"], fields["s2_21"], "CONTRIBUTES_TO_TOTAL", "irs_form_field_reviewed")
    edge(fields["s2_17c"], fields["s2_21"], "CONTRIBUTES_TO_TOTAL", "irs_form_field_reviewed")
    edge(fields["s2_21"], fields["1040_23"], "FEEDS_FIELD", "irs_instructions_reviewed")
    edge(fields["8995_15"], fields["1040_13a"], "FEEDS_FIELD", "irs_instructions_reviewed")
    edge(fields["a_1"], fields["a_4"], "CONTRIBUTES_TO_DEDUCTION", "irs_instructions_reviewed")
    edge(fields["a_2"], fields["a_3"], "MULTIPLIED_BY_7_5_PERCENT", "irs_instructions_reviewed")
    edge(fields["a_3"], fields["a_4"], "SUBTRACTED_FROM", "irs_instructions_reviewed")
    edge(fields["a_4"], fields["a_17"], "CONTRIBUTES_TO_TOTAL", "irs_form_field_reviewed")
    for key in ("a_5b", "a_8a", "a_11", "a_12"):
        edge(fields[key], fields["a_17"], "CONTRIBUTES_TO_TOTAL", "irs_form_field_reviewed")
    edge(fields["a_17"], fields["1040_12e"], "FEEDS_FIELD", "irs_instructions_reviewed")
    edge(fields["1040_1a"], fields["1040_9"], "CONTRIBUTES_TO_TOTAL", "irs_form_field_reviewed")
    edge(fields["1040_2b"], fields["1040_9"], "CONTRIBUTES_TO_TOTAL", "irs_form_field_reviewed")
    edge(fields["1040_3b"], fields["1040_9"], "CONTRIBUTES_TO_TOTAL", "irs_form_field_reviewed")
    edge(fields["1040_7a"], fields["1040_9"], "CONTRIBUTES_TO_TOTAL", "irs_form_field_reviewed")
    edge(fields["1040_8"], fields["1040_9"], "CONTRIBUTES_TO_TOTAL", "irs_form_field_reviewed")
    edge(fields["1040_9"], fields["1040_11a"], "CONTRIBUTES_TO_AGI", "irs_form_field_reviewed")
    edge(fields["1040_10"], fields["1040_11a"], "SUBTRACTED_FROM", "irs_form_field_reviewed")
    edge(fields["1040_11a"], fields["1040_11b"], "COPIED_TO", "irs_form_field_reviewed")
    edge(fields["1040_11b"], fields["a_2"], "FEEDS_FIELD", "irs_form_field_reviewed")
    edge(fields["1040_19"], fields["1040_24"], "CONTRIBUTES_TO_TOTAL_TAX", "candidate")
    edge(fields["1040_23"], fields["1040_24"], "CONTRIBUTES_TO_TOTAL_TAX", "irs_form_field_reviewed")
    # W-2 wages and withholding are separate source fields and separate concepts.

    # Official IRS source references reviewed during the initial research pass.
    references = [
        ("rule:1040-instructions-2025", "2025 Instructions for Form 1040", "https://www.irs.gov/instructions/i1040gi"),
        ("rule:1040-form-2025", "2025 Form 1040", "https://www.irs.gov/pub/irs-pdf/f1040.pdf"),
        ("rule:8949-instructions-2025", "2025 Instructions for Form 8949", "https://www.irs.gov/instructions/i8949"),
        ("rule:schedule-d-instructions-2025", "2025 Instructions for Schedule D", "https://www.irs.gov/instructions/i1040sd"),
        ("rule:schedule-1-form-2025", "2025 Schedule 1", "https://www.irs.gov/pub/irs-pdf/f1040s1.pdf"),
        ("rule:schedule-2-form-2025", "2025 Schedule 2", "https://www.irs.gov/pub/irs-pdf/f1040s2.pdf"),
        ("rule:k1-partner-instructions-2025", "2025 Partner's Instructions for Schedule K-1", "https://www.irs.gov/instructions/i1065sk1"),
        ("rule:8582-instructions-2025", "2025 Instructions for Form 8582", "https://www.irs.gov/instructions/i8582"),
        ("rule:8889-instructions-2025", "2025 Instructions for Form 8889", "https://www.irs.gov/instructions/i8889"),
        ("rule:schedule-a-instructions-2025", "2025 Instructions for Schedule A", "https://www.irs.gov/instructions/i1040sca"),
        ("rule:8959-instructions-2025", "2025 Instructions for Form 8959", "https://www.irs.gov/instructions/i8959"),
        ("rule:8960-instructions-2025", "2025 Instructions for Form 8960", "https://www.irs.gov/instructions/i8960"),
        ("rule:8995-instructions-2025", "2025 Instructions for Form 8995", "https://www.irs.gov/instructions/i8995"),
        ("rule:schedule-b-form-2025", "2025 Schedule B", "https://www.irs.gov/pub/irs-prior/f1040sb--2025.pdf"),
        ("rule:schedule-a-form-2025", "2025 Schedule A", "https://www.irs.gov/pub/irs-pdf/f1040sa.pdf"),
    ]
    for node_id, label, uri in references:
        graph.add_node(
            node_id, kind="RuleReference", label=label, tax_year=year,
            source_uri=uri, status="source_reviewed_not_yet_encoded"
        )
    for rule_id, target in [
        ("rule:1040-instructions-2025", output_ids["Form 1040"]),
        ("rule:1040-form-2025", output_ids["Form 1040"]),
        ("rule:8949-instructions-2025", output_ids["Form 8949"]),
        ("rule:schedule-d-instructions-2025", output_ids["Schedule D"]),
        ("rule:schedule-1-form-2025", output_ids["Schedule 1"]),
        ("rule:schedule-2-form-2025", output_ids["Schedule 2"]),
        ("rule:k1-partner-instructions-2025", output_ids["Schedule E"]),
        ("rule:8582-instructions-2025", output_ids["Form 8582"]),
        ("rule:8889-instructions-2025", output_ids["Form 8889"]),
        ("rule:schedule-a-instructions-2025", output_ids["Schedule A"]),
        ("rule:8959-instructions-2025", output_ids["Form 8959"]),
        ("rule:8960-instructions-2025", output_ids["Form 8960"]),
        ("rule:8995-instructions-2025", output_ids["Form 8995"]),
        ("rule:schedule-b-form-2025", output_ids["Schedule B"]),
        ("rule:schedule-a-form-2025", output_ids["Schedule A"]),
    ]:
        edge(rule_id, target, "INSTRUCTION_FOR", "official_irs_source_reviewed")

    return graph

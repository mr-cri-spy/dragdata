"""In-memory graph model and explainability traversal. A durable graph store is future work."""
from typing import Any
import networkx as nx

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

def build_demo_graph(tax_year: int, rule_version: str, inputs: list[dict[str, Any]], total: float) -> TaxKnowledgeGraph:
    graph = TaxKnowledgeGraph()
    concept_id = f"concept:wage-income:{tax_year}"
    calc_id = f"calculation:wage-aggregation:{tax_year}"
    output_id = f"output:1040-line-1a:{tax_year}"
    graph.add_node(concept_id, kind="TaxConcept", label="Wage income", tax_year=tax_year)
    for index, item in enumerate(inputs, start=1):
        field_id = f"synthetic:w2-{index}:box-1:{tax_year}"
        graph.add_node(field_id, kind="SourceField", label=f"Synthetic W-2 {index}, box 1",
                       value=item["amount"], currency="USD", tax_year=tax_year,
                       source_document=item["document_id"], privacy="synthetic")
        graph.add_edge(field_id, calc_id, "INPUT_TO")
    rule_id = f"rule:wage-aggregation:{rule_version}"
    graph.add_node(rule_id, kind="RuleVersion", label=f"Demo mapping rule {rule_version}",
                   tax_year=tax_year, status="approved_for_demo_only",
                   source_uri="https://www.irs.gov/forms-pubs/about-form-1040")
    graph.add_node(calc_id, kind="Calculation", label="Synthetic wage aggregation",
                   operation="sum", result=total, currency="USD", tax_year=tax_year,
                   reproducible=True)
    graph.add_edge(rule_id, calc_id, "EXECUTED_BY")
    graph.add_edge(calc_id, concept_id, "PRODUCES")
    graph.add_node(output_id, kind="OutputField",
                   label=f"Form 1040 ({tax_year}), line 1a — demonstration",
                   value=total, currency="USD", tax_year=tax_year, privacy="synthetic")
    graph.add_edge(concept_id, output_id, "MAPS_TO")
    return graph

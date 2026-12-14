# Tax ontology

## Why an ontology

A form label is not a stable business concept. The ontology provides a shared vocabulary for the tax domain, while form versions describe how that domain is represented in a particular year's paperwork.

## Core classes

| Class | Meaning |
|---|---|
| Taxpayer | A person associated with a tax filing |
| TaxHousehold | A filing context, including spouse/dependent relationships |
| SourceDocument | A customer-provided or authoritative document |
| EvidenceAssertion | A claim extracted from a document with page/field provenance |
| TaxConcept | A stable domain meaning such as wage income or taxable interest |
| Form | A logical form identity, such as Form 1040 |
| FormVersion | A specific form/revision for a tax year |
| FieldConcept | A stable semantic field meaning |
| FieldVersion | A specific line, box or checkbox in one form version |
| TaxRule | A logical rule identity |
| TaxRuleVersion | A year/effective-date-specific rule definition |
| Calculation | A named computational dependency |
| CalculationRun | One execution with actual inputs and outputs |
| TaxReturn | A return package and its lifecycle state |
| ValidationFinding | A warning, error, mismatch or review request |

## Stable concepts versus year-specific fields

A stable concept such as WageIncome can be represented by a different field version on Form 1040 in different tax years. An identifier must include form identity and version, for example urn:dragdata:field:form1040:2025:line-1a. Do not identify a field only as line_1a.

## Syntax, semantics and ontology

- Syntax is the representation structure: identifiers, datatypes, serialization and shape.
- Semantics is what a value or relationship means in the tax domain.
- Ontology is the explicit model of domain classes, properties, constraints and logical relationships.
- Knowledge graph is the populated network of entities and assertions that use the ontology.

## Relationship design

SourceField -> SUPPORTS -> EvidenceAssertion -> NORMALIZES_TO -> TaxConcept

FieldVersion -> REPRESENTS_CONCEPT -> TaxConcept

CalculationRun -> EXECUTED_RULE -> TaxRuleVersion

CalculationRun -> CONSUMED -> EvidenceAssertion

CalculationRun -> PRODUCED -> OutputFieldAssertion

A calculation node is preferable to a simple input-to-output edge when there are multiple inputs, conditions, formulas, rounding rules and a need to preserve an execution record.

The ontology files are an initial project vocabulary, not an IRS-endorsed standard. They need review against the complete form inventory and tax-domain feedback.

## Vocabulary used by the running temporal graph

| Node kind | Meaning |
|---|---|
| TaxYear | One tax year; projected as `tax:TaxYear` in RDF |
| SourceFieldVersion | A source-side field version; subclass of `FieldVersion` in the OWL vocabulary |
| OutputFieldVersion | An output-side field version; subclass of `FieldVersion` in the OWL vocabulary |
| RuleParameter | A parameter value associated with a tax-rule version; represented by its own OWL class |
| TaxField / Evidence | Source document box, or an evidence requirement |
| TaxRule | Year-specific parameter (exported as `RuleParameter`) |
| Calculation / RuleVersion | Year-specific formula and its IRS authority |
| OutputField | Logical return field with a printed line per year |

Arcs: `INPUT_TO` (exported `DEPENDS_ON`), `PRODUCES` (`CALCULATED_BY`), `MAPS_TO`, `GOVERNED_BY`, `VALID_FOR`. The Foundry specification declares 16 object types and 10 link types; some have only synthetic seed rows. The wider class list above is design intent.

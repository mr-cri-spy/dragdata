# Stage A baseline — Microsoft Copilot

- Product: Microsoft Copilot (copilot.microsoft.com, redirected to copilot.com), signed in with the owner's personal Microsoft account
- Mode shown in UI: "Auto" (no model name displayed)
- Date: 14 December 2026, about 23:25 IST (17:55 UTC)
- Prompt: `stage-a-prompt.txt` (SHA-256 d6377651d1f8a284c7d9e8f7e7b96cc6a73bb6bfd78095aca70c3b4e4db83b87), submitted as one line
- Capture: rendered page text via the browser's text extraction. Tables and code blocks lost their markdown formatting. Citation chips appear as "irs", "irs +1" and similar. The text is otherwise verbatim; UI suggestion chips after the answer are omitted.

---

Executive Recommendation

Build three separate but linked systems, not one:

Public Tax Knowledge Graph (Authoritative Tax Knowledge Layer)

Contains IRS-, Treasury-, and statute-derived knowledge.
No taxpayer data.
Versioned and bitemporal.
RDF/OWL + SHACL + document store.
Serves research, citation, rule discovery, and traceability.

Taxpayer Evidence Graph (Case Layer)

Contains taxpayer facts, uploaded documents, extracted evidence, workpapers, elections, and assumptions.
Strictly separated from public knowledge.
Access-controlled and auditable.

Tax Preparation Execution Layer

Deterministic calculations, form production, validations, workflow state, approvals, and audit logs.
LLMs never approve returns and never execute authoritative calculations.
Calculation engine is deterministic and testable.

The graph should function like a legal/research system, while actual tax preparation should function more like a regulated workflow system.

1. Source / Authority Matrix

A critical mistake is treating all IRS.gov content as legal authority.

IRS itself explicitly distinguishes among statutes, regulations, published guidance, FAQs, and other materials. The IRC is enacted by Congress. Treasury Regulations interpret and implement the IRC. The Internal Revenue Bulletin (IRB) is the official publication mechanism for IRS published guidance.
irs
+1

Authority hierarchy
Source Examples Authority Status Graph Treatment
U.S. Constitution Taxing power Highest Reference only
Statutes IRC / Title 26 USC Binding law Core authority
Treasury Regulations 26 CFR Binding regulation Core authority
Treasury Decisions Published in IRB and CFR Regulatory authority Core authority
Revenue Rulings IRB Precedential IRS guidance Authority
Revenue Procedures IRB Official IRS guidance Authority
Notices IRB Official IRS guidance Authority
Announcements IRB Official IRS guidance Authority
Tax treaties Treaty materials Binding where applicable Authority
Court decisions Tax Court, District Court, Circuit Courts, Supreme Court Judicial authority Authority layer
Private Letter Rulings PLRs Not precedential Persuasive only
Chief Counsel Advice CCA Not precedential Persuasive only
IRS Publications Pub. 17, etc. Explanatory Informational
Form Instructions Form 1040 instructions Explanatory operational guidance Informational
Forms Form 1040, Schedule C Operational artefacts Structured model source
FAQs IRS FAQs Generally not precedential unless formally published in IRB Informational with reliance metadata
Internal Revenue Manual (IRM) IRM Internal operating guidance Operational
MeF schemas XML schemas Filing specification Technical authority
MeF reject rules Business rules Operational validation rules Technical authority
Press releases Newsroom Informational Informational

IRS explicitly states that the Internal Revenue Bulletin is the authoritative instrument for publishing official rulings and procedures.
irs
+1

IRS also states that FAQs generally are not precedential and may not be relied on as case authority unless published in the IRB or otherwise designated.
irs

Internal Revenue Manual (IRM)

The IRM is the IRS's official internal manual and is publicly available.
irs

Treat:

Plain Text
IRM.authority_level = operational
IRM.binding_on_taxpayer = false
IRM.binding_on_IRS_staff = internal policy

Never let an agent cite IRM as if it were statutory authority.

MeF Artifacts

Important distinction:

Some MeF information is public.

IRS states that schemas and business rules are distributed via the registered-user portal and e-services mailbox through the Secure Object Repository (SOR). Access requires an active registered e-services account.
irs
+2

Therefore:

Plain Text
Public:
MeF documentation
Publications
Release memos
Certain schema references

Restricted:
Current schema packages
Business rule packages
SOR distributions

Do not assume public API access.

2. Proposed Ontology
Core principle

Separate:

Plain Text
Legal Concept
Rule
Document
Form
Field
Calculation
Evidence
Taxpayer Fact

These are not the same thing.

Major Classes
Class Purpose
LegalSource
Statute
Regulation
RevenueRuling
RevenueProcedure
Notice
Announcement
CourtDecision
IRSPublication
FAQ
IRMSection
TaxConcept
TaxRule
Form
Schedule
FormField
CalculationFormula
EligibilityTest
FilingRequirement
Threshold
TaxYear
Version
Citation
EvidenceRequirement
GlossaryTerm
Taxpayer Layer Classes
Class
Taxpayer
Return
FilingStatus
Household
Person
BusinessEntity
Asset
IncomeItem
ExpenseItem
Election
TaxPosition
SupportingDocument
EvidenceAssertion

Public knowledge graph and taxpayer graph should never share storage.

Example Relationships
Plain Text
Statute
-> interpreted_by
-> Regulation

Regulation
-> implemented_via
-> TaxRule

TaxRule
-> applies_to
-> TaxConcept

TaxRule
-> reported_on
-> FormField

FormField
-> belongs_to
-> Form

TaxRule
-> requires_evidence
-> EvidenceRequirement

EvidenceRequirement
-> satisfied_by
-> EvidenceAssertion

EvidenceAssertion
-> supported_by
-> SupportingDocument
Identifiers

Use immutable URIs:

Plain Text
irs:usc26-24
irs:cfr26-1.24-1
irs:rr-2024-15
irs:rp-2024-10
irs:notice-2024-50
irs:form1040-2025
irs:form1040-ln11-2025

Never use page titles as identifiers.

Tax-Year Modelling

Bad:

Plain Text
ChildTaxCredit
amount = 2400

Good:

Plain Text
ChildTaxCredit
hasRuleVersion

RuleVersion
taxYear=2025
effectiveDate=...

All eligibility tests and amounts must be versioned.

Units

Explicit units:

Plain Text
USD
percent
count
months
days
tax_year
filing_status

Never store naked numerics.

SHACL Constraints

Example:

Plain Text
FormField
mustHave:
lineNumber
formVersion
taxYear
Plain Text
EligibilityRule
mustHave:
authorityCitation
effectivePeriod
3. Provenance, Versions, Supersession, Bitemporal

Use a provenance model similar to W3C PROV.

Document Version Entity
Plain Text
DocumentVersion

Attributes:

Plain Text
source_url
publication_date
retrieval_date
checksum
parser_version
Supersession

Example:

Plain Text
Rev Proc 2026-1
supersedes
Rev Proc 2025-1

The IRB itself frequently identifies superseded guidance.
irs

Bitemporal Model

Store:

Valid Time

When law applies.

Plain Text
effective_from
effective_to
System Time

When system learned it.

Plain Text
ingested_at
retired_at

Example:

Plain Text
BonusDepreciationRule

valid:
2025-01-01

known:
2025-05-03

This enables reconstruction of prior advice.

4. Separation of Graphs
Public Knowledge Graph

Contains:

Plain Text
law
guidance
forms
instructions
field mappings
calculations

No taxpayer data.

Taxpayer Evidence Graph

Contains:

Plain Text
W-2
1099
K-1
receipts
basis schedules
attachments

PII confined here.

Execution Graph

Contains:

Plain Text
workflow
agent actions
approvals
task status
validation results
Telemetry Store

Contains:

Plain Text
prompts
retrieval logs
agent traces
token usage
human interventions

Never mix telemetry with taxpayer facts.

5. Agent Workflow
Plain Text
SOURCE INGESTION
|
v
DOCUMENT CLASSIFIER
|
v
DOCUMENT PARSER
|
v
CITATION EXTRACTION
|
v
CONCEPT MAPPING
|
v
KNOWLEDGE GRAPH UPDATE
|
v
RULE RESEARCH
|
--------------------------------
| |
v v
TAXPAYER FACT GRAPH RETRIEVED AUTHORITY
| |
-----------MERGE---------------
|
v
TAX ANALYSIS AGENT
|
v
HUMAN PROFESSIONAL REVIEW
|
v
DETERMINISTIC CALCULATION
|
v
VALIDATION ENGINE
|
v
HUMAN APPROVAL
|
v
FORM GENERATION
|
v
E-FILE PACKAGE

Critical rule:

Plain Text
LLM:
may research
may classify
may draft

LLM:
may NOT approve
may NOT calculate authoritative tax results
may NOT file returns
6. Graph + RAG + RDF + Relational + OKF
RDF / OWL

Best for:

Plain Text
authority graph
citations
legal relationships
ontology

Not ideal for:

Plain Text
large transactional taxpayer records
SHACL

Best for:

Plain Text
data quality rules
graph validation
field constraints

Not a calculation engine.

Relational Database

Best for:

Plain Text
returns
line values
workpapers
status tracking

Examples:

Plain Text
PostgreSQL
SQL Server
Object Storage

Best for:

Plain Text
PDFs
Forms
W-2s
Images
XML

Not for graph traversal.

Hybrid RAG

Use:

Plain Text
Vector retrieval
+
Graph retrieval
+
Metadata filtering

Example:

Plain Text
Question:
Can taxpayer claim AOTC?

Retrieve:
IRC section
regulation
instructions
Form 8863
taxpayer evidence

Then synthesize.

Open Knowledge Format (OKF)

Use as interchange layer:

Plain Text
documents
citations
entities
relationships
provenance

Useful for:

Plain Text
reproducible ingestion
cross-vendor portability

Not a replacement for:

Plain Text
RDF store
database
workflow engine
7. Security / Governance
Zero Trust

Separate:

Plain Text
Public KG
Case Graph
Execution Layer

Physically and logically.

Prompt Injection Defence

Never let retrieved content issue instructions.

Convert retrieval to:

JSON
{
"source": "...",
"authority_level": "...",
"citations": [...]
}

before entering model context.

Evidence Rules

Never allow:

Plain Text
missing evidence => zero

Instead:

Plain Text
missing evidence => unresolved

State:

Plain Text
Insufficient evidence
Human Gates

Required approvals:

Plain Text
position creation
material overrides
return signing
e-file submission
Auditability

Every output should provide:

Plain Text
Fact
Evidence
Authority
Rule
Calculation
Reviewer
Timestamp
8. Phased Roadmap
Phase 1

Knowledge Graph MVP

Sources:

Plain Text
IRC
Treasury Regulations
Forms
Instructions
Publications
IRB guidance

Acceptance:

citation lineage works
authority hierarchy works
supersession works
Phase 2

Individual Return MVP

Focus:

Plain Text
1040
W-2
1099-INT
1099-DIV
1098
Schedule A

Acceptance:

reproduce official examples
line-level traceability
Phase 3

Credits

Plain Text
CTC
AOTC
EITC
Childcare

Acceptance:

evidence requirements enforced
uncertainty surfaced
Phase 4

Business Returns

Plain Text
Schedule C
1065
1120-S
Metrics
Knowledge Layer
Plain Text
citation precision
authority classification accuracy
supersession accuracy
Extraction
Plain Text
entity precision
entity recall
Tax Layer
Plain Text
calculation parity
form validation pass rate
rejection rate
Governance
Plain Text
human override rate
uncertain-answer rate
audit completeness
First Vertical Slice (Recommended)

Do not start with all IRS content.

Start with:

Plain Text
1040
W-2
1099-INT
1099-DIV
1098 mortgage interest
Schedule A

Sources:

Plain Text
IRC sections
relevant regulations
1040 instructions
Schedule A instructions
relevant publications
applicable IRB guidance

This slice is small enough to govern and large enough to validate the architecture.

Vendor-Neutral Core

Core stack:

Plain Text
Object Storage
PostgreSQL
RDF Triple Store
Vector Store
Workflow Engine
SHACL Validator
Deterministic Tax Engine
LLM Layer

All vendor-independent.

Palantir Foundry vs Microsoft Fabric IQ
Palantir Foundry
Documented strengths
ontology-centric architecture
lineage and provenance
operational workflows
governance
entity resolution
graph-style modelling

Good fit for:

Plain Text
knowledge graph
case graph
auditability
workflow
Requires validation

You would need tenant testing for:

Plain Text
large-scale tax ontology maintenance
RDF/OWL interoperability depth
SHACL integration approach
MeF-specific pipelines

Those capabilities are not established merely by marketing claims.

Microsoft Fabric + Copilot/Fabric Intelligence Capabilities
Documented strengths
lakehouse architecture
Power BI
data engineering
governance integrations
Microsoft ecosystem alignment

Good fit for:

Plain Text
storage
analytics
data pipelines
monitoring
Requires tenant testing

You should validate:

Plain Text
ontology lifecycle management
legal-knowledge graph scale
deep RDF support
reasoning performance
agent governance

in a live environment before committing.

Major Risks / Open Questions
Legal hierarchy modelling is harder than ingestion.
Tax year/version management becomes dominant after year two.
IRS guidance can conflict with older publications.
Court decisions may narrow or invalidate guidance.
MeF artefacts have public and restricted components; ingestion strategy must respect access controls.
irs
+2
Determining authoritative status of FAQs requires explicit metadata. IRS states FAQs generally are not precedential unless published in the IRB or otherwise designated.
irs
Reconstructing historical advice requires true bitemporal storage from day one.
Source List

Primary sources used:

IRS: Tax Code, Regulations and Official Guidance
https://www.irs.gov/privacy-disclosure/tax-code-regulations-and-official-guidance
irs

IRS: Internal Revenue Bulletins
https://www.irs.gov/internal-revenue-bulletins
irs

IRS: General Overview of Taxpayer Reliance on Guidance Published in the Internal Revenue Bulletin and FAQs
https://www.irs.gov/newsroom/general-overview-of-taxpayer-reliance-on-guidance-published-in-the-internal-revenue-bulletin-and-faqs
irs

IRS: Internal Revenue Manual
https://www.irs.gov/irm
irs

IRS: Modernized e-File Schemas and Business Rules
https://www.irs.gov/e-file-providers/modernized-e-file-mef-schemas-and-business-rules
irs

IRS: MeF User Guides and Publications
https://www.irs.gov/e-file-providers/modernized-e-file-mef-user-guides-and-publications
irs

eCFR Title 26 (Treasury Regulations)
https://www.ecfr.gov/current/title-26
ecfr

IRS IRB examples showing supersession and authoritative publication practices.
irs
+1

This architecture is the one I would use if the goal is eventually reaching a tax-professional-grade research and preparation platform while preserving legal traceability, auditability, and regulator scrutiny.

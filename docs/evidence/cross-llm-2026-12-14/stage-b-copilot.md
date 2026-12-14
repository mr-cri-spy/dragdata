# Stage B review — Microsoft Copilot

- Product: Microsoft Copilot web, new chat, mode "Auto", owner's account
- Date: 14 December 2026, about 23:59 IST (18:29 UTC). Sending needed a "verify you are human" check, which the owner completed.
- Input: `stage-b-prompt.txt` plus the anonymized packet (A = Gemini, B = Claude, C = Copilot; key not shown to the model). Pasted text verified in the page before sending: whitespace-normalized SHA-256 equals the packet's.
- Conversation: https://copilot.com/chat/conversation/57d567de-adc3-4fbd-b7a3-5984b24015a9 (owner's account)
- Capture: rendered page text; tables lost formatting; text otherwise verbatim. UI suggestion chips omitted.

---

Independent Architecture Review Board Assessment
Executive Summary

Overall ranking

Output B - Strongest overall, primarily because it explicitly distinguishes verified from unverified claims, avoids overcommitting to vendor/product assertions, includes legal/compliance considerations, and treats uncertainty appropriately.
Output A - Strong technical architecture and ontology design, but weakened by several unsupported product claims, future-dated references, speculative platform comparisons, and a few legal-authority assertions that need verification.
Output C - Sound high-level architecture and authority hierarchy, but substantially less detailed, less rigorous on provenance mechanics, testing, governance, and operational implementation.
1. Correct and Mutually Supported Recommendations

The following recommendations appear in A, B, and C and should be retained.

1. Separate public tax knowledge from taxpayer data

Supported by: A, B, C

All three correctly recommend:

Public authority knowledge graph
Taxpayer evidence/case layer
Separate execution/agent/telemetry layer

This is essential for:

Privacy
IRS compliance
Provenance
Auditing
Future FedRAMP / agency deployment

Board assessment: Strong consensus recommendation.

2. LLMs should not calculate taxes

Supported by: A, B, C

All three recommend:

LLMs for classification, extraction, drafting, research
Deterministic engine for:
tax calculations
thresholds
phase-outs
validation

Board assessment: Correct.

Tax calculations are legal determinations and must be reproducible, testable, version-controlled, and auditable.

3. Authority hierarchy must be explicit

Supported by: A, B, C

All correctly distinguish:

IRC / Statutes
Treasury Regulations
IRB guidance
Forms
Instructions
Publications
FAQs
IRM

Board assessment: Critical requirement.

Many KG projects fail because informational guidance is treated as equivalent to primary authority.

4. Bitemporal modelling is required

Supported by: A, B, C

All recommend:

Valid/effective time
System/transaction time

This is especially important because:

tax law changes retroactively
forms change
IRS guidance is superseded
audit reconstruction requires historical replay

Board assessment: Mandatory.

5. Tax year versioning must be first-class

Supported by: A, B, C

All correctly reject timeless entities such as:

Form1040
ChildTaxCredit
StandardDeduction

without tax-year versions.

Board assessment: Mandatory.

6. Human-in-the-loop review

Supported by: A, B, C

All require professional review before filing-related actions.

Board assessment: Strongly supported.

2. Unique Insights Worth Retaining
From Output A
A1. Explicit authority tiers

The authorityTier model is particularly useful:

statute
regulation
IRB guidance
form
publication
FAQ
etc.

This should be retained.

A2. FactAssertion valueState

The state model:

ASSERTED
DERIVED
MISSING
UNVERIFIED
NOT_APPLICABLE

is one of the strongest ontology elements in any proposal.

Better than simple nullable fields.

Retain.

A3. Explicit FormLine dependency DAG

The line dependency graph is valuable.

Useful for:

traceability
recomputation
impact analysis

Retain.

From Output B
B1. Explicit uncertainty management

B repeatedly states:

"I could not verify..."

This is the most responsible treatment of platform and product claims.

Retain the epistemic discipline.

B2. Disagreement nodes

Proposal:

Disagreement

for conflicts between:

instructions
regulations
publications
case law

is excellent.

Retain.

B3. Filing outside system authority

B uniquely emphasises:

Filing decision is outside system authority.

This is an important safety control.

Retain.

B4. Regulatory positioning

B is the only proposal that substantially addresses:

Circular 230
PTIN implications
preparer obligations
product-positioning risk

Retain.

From Output C
C1. Court decisions as first-class authority

C includes:

Tax Court
District Court
Circuit Courts
Supreme Court

more explicitly than A.

This is correct and should be retained.

C2. TaxRule vs LegalConcept vs FormField separation

A very useful conceptual decomposition.

Retain.

3. Contradictions and Incompatible Design Decisions
Contradiction 1: Scope of court decisions
Output A

Court decisions mostly absent from ontology core.

Outputs B/C

Treat court decisions as an authority layer.

Board decision

B/C are stronger.

The final architecture must model:

Supreme Court
Circuit Court
Tax Court
District Court

as authority sources.

Contradiction 2: Graph technology strategy
Output A

Recommends:

RDF
Property graph
Graph-RAG
Multiple graph representations
Output B

Recommends:

Postgres-first
defer specialised graph databases
Board decision

Start closer to B.

Reason:

IRS-scale ontology is manageable without introducing:

RDF store
property graph
GraphRAG stack

on day one.

Maintain export capability to RDF.

Contradiction 3: OKF dependency
Output A

Places significant emphasis on OKF.

Output B

Questions maturity and recommends verification.

Output C

Uses only as optional interchange.

Board decision

B/C are stronger.

OKF should be:

optional
experimental
non-critical

until maturity is independently verified.

Contradiction 4: e-file package generation
A

Generates MeF XML.

C

Includes e-file package output.

B

Explicitly excludes filing from v1.

Board decision

B is safer.

Phase 1 should stop before transmission.

4. Unsupported Claims / Weakly Supported Product Assertions
Output A

Contains the largest number of claims requiring verification.

Examples:

Microsoft Fabric IQ claims

Claims such as:

no built-in versioning
manual graph refresh
regional limitations
decimal limitations

are not accompanied by primary documentation.

Need verification.

Foundry IQ references

Appears to merge:

Palantir Foundry
Microsoft Foundry IQ

terminology in ways that need validation.

OKF

Presented as an emerging standard.

This requires independent verification.

Tax-year 2026 platform references

Several future-looking version numbers and platform states appear asserted rather than proven.

Output B

Strongest discipline.

Frequently labels:

uncertain claims
unverified product status
assumptions

Very few unsupported assertions.

Output C

Uses "irs +1" style references that are not auditable citations.

Many claims are directionally correct but insufficiently sourced.

5. Legal Authority Review
Strong
A

Correctly distinguishes:

IRC
Regulations
IRB
Publications
IRM
B

Best discussion of authority and legal status.

C

Best incorporation of:

Tax Court
District Court
Circuit Court
Supreme Court
Issues
A

The statement regarding taxpayer reliance and FAQ penalty-relief treatment should be validated against current IRS guidance and regulations before codification.

C

Treats "official IRS guidance" somewhat broadly for notices and announcements without discussing differing precedential status.

All outputs

Need fuller handling of:

judicial hierarchy
Golsen rule implications
jurisdiction-specific precedent

if system expands beyond filing mechanics.

6. Tax Year / Versioning Assessment
Area A B C
Form versioning Excellent Excellent Good
Rule versioning Excellent Excellent Good
Tax-year modelling Excellent Excellent Good
Supersession Excellent Excellent Good
Replayability Excellent Excellent Moderate

Winner: A and B (tie).

7. Provenance Assessment
A

Very strong:

hashes
source links
audit bundles
provenance chain
B

Strongest overall provenance design.

Includes:

retrievedAt
parserVersion
licence/terms
content hash
citation validation
C

Correct direction but less complete.

Winner: B

8. Agent Safety Review
Output A

Strong:

no autonomous calculation
professional sign-off
approval gates

Concern:

more autonomous workflow than necessary.
Output B

Strongest controls.

Explicitly prevents:

autonomous filing
autonomous rule activation
autonomous authority selection

Winner.

Output C

Good but lighter-weight.

Less detailed control design.

9. Scalability & Operational Risks
Underestimated by A

Potential complexity:

RDF
Property Graph
Graph-RAG
OKF
PostgreSQL
Object Store

This is a large operational footprint.

Risk: overengineering.

B

Most pragmatic.

Starts with:

Postgres
Object storage
selective graph layers

Operationally stronger.

C

Architecturally sound but lacking deployment details.

10. Scorecard
Dimension A B C
Tax-source accuracy 4 5 4
Ontology quality 5 5 4
Temporal/versioning 5 5 4
Provenance 5 5 3
Agent safety 4 5 4
Technical feasibility 3 5 4
Platform neutrality 4 5 4
Evaluation rigor 4 5 3
Output A: 4.25/5

Excellent architecture and ontology. Penalised for speculative platform assertions and architectural complexity.

Output B: 5/5

Best balanced proposal. Most rigorous treatment of uncertainty, governance, compliance and feasibility.

Output C: 3.75/5

Good concepts and authority model, but less implementation depth and weaker validation rigor.

Final Consolidated Architecture
Adopt
Public Authority Layer

Supported by A, B, C

Store:

IRC
Treasury Regulations
IRB guidance
Court decisions
Forms
Instructions
Publications
FAQs
IRM

with explicit authority tiers.

Change: Add court hierarchy (from C/B).

Taxpayer Evidence Layer

Supported by A, B, C

Store:

documents
extracted facts
workpapers
reviewer decisions

Separate storage and access controls.

Deterministic Tax Engine

Supported by A, B, C

Rules as code.

No LLM arithmetic.

No LLM authoritative determinations.

Bitemporal Provenance

Supported by A, B, C

Every artefact:

effective_from
effective_to
recorded_at
retired_at

Plus:

content hash
retrieval source
parser version

(augmented from B).

Ontology Core

Supported by A, B, C

Core entities:

LegalProvision
CourtDecision
TaxConcept
TaxRule
FormVersion
FormLine
Threshold
EvidenceRequirement
FactAssertion
Citation
ReviewDecision
Fact State Model

Supported primarily by A

Retain:

ASSERTED
DERIVED
MISSING
UNVERIFIED
NOT_APPLICABLE

because it prevents silent data corruption.

Governance

Supported mostly by B

Mandatory:

rule activation approval
extraction review
final reviewer approval
disagreement escalation
Storage Strategy

Modified from A and B.

Phase 1

PostgreSQL
Object Storage
Vector index
Git

Not required initially

dedicated property graph
GraphRAG platform
OKF dependency

Add later only if justified.

Dissent / Risk Register
Risk Severity
Judicial precedent modelling incomplete High
Annual maintenance burden underestimated High
MeF licensing/access assumptions may change High
Platform product claims not independently verified High
Overengineering graph stack Medium
Agent explanation may be mistaken for legal advice High
Retroactive legislation replay errors High
Citation drift due to IRS content changes Medium
Human-review fatigue Medium
Cross-tenant data leakage Critical
Claims Requiring Human / Tax Professional Verification
Current IRS treatment of FAQ reliance and penalty-relief applicability.
Specific MeF schema/business-rule access arrangements.
Circular 230 implications for AI-assisted preparation workflows.
PTIN/e-file provider obligations for proposed deployment model.
Any Microsoft Fabric IQ capability claims.
Any Foundry IQ capability claims.
OKF maturity, governance and adoption status.
Rules derived from Notices, Announcements, PLRs, or CCAs.
Jurisdiction-specific court-precedent handling.
Any tax-year-specific thresholds, credits, deductions or inflation adjustments before production release.
Final Board Recommendation

Use Output B as the architectural baseline, incorporate A's ontology, provenance, fact-state modelling and line-dependency concepts, and add C's stronger authority coverage for courts and legal-source hierarchy. Avoid committing to OKF, Fabric IQ, Foundry capability assumptions, GraphRAG, or e-filing automation until independently validated through primary documentation and pilot implementation.

# Cross-LLM run — 14 December 2026

This executes the protocol in [`docs/IRS_ONTOLOGY_MULTI_LLM_EVALUATION.md` §12](../../IRS_ONTOLOGY_MULTI_LLM_EVALUATION.md). The models were driven through their consumer web apps in the owner's Chrome, signed in to the owner's accounts. Only the public research question was sent; no taxpayer or private data.

## Prompts

| Stage | File | SHA-256 | Characters |
|---|---|---|---|
| A — baseline | `stage-a-prompt.txt` | d6377651d1f8a284c7d9e8f7e7b96cc6a73bb6bfd78095aca70c3b4e4db83b87 | 2,399 |
| B — cross-review | `stage-b-prompt.txt` | 5685172e77d7ac3b62e6c7fdbce1107ed3fb29cca138caf9dc8a5bb8f6c456ed | 1,354 |

Both are the protocol's exact wording with line breaks joined into one line, because Enter submits in all three apps. The same string was sent to every model. Each submission was checked in the page before sending: same length, same start and end.

## Runs

| Provider | Product and model shown | Stage A | Stage B review |
|---|---|---|---|
| Microsoft | Copilot web, mode "Auto" | Captured: `stage-a-copilot.md` | **Captured:** `stage-b-copilot.md` (owner cleared a human-verification check) |
| Google | Gemini web, "Neon" | Captured: `stage-a-gemini.md` | Submitted; still reasoning after 20+ minutes when last checked. Capture `stage-b-gemini.md` from the owner's Gemini history when it finishes |
| Anthropic | claude.ai incognito, "Haiku 5.5" Medium | Captured: `stage-a-claude.md` | **Pending (not run)**: the account's weekly usage went from 62% to 89% during this session |

## Stage B packet

The three Stage A answers were anonymized as **A = Gemini, B = Claude, C = Copilot**, keeping each verbatim body after the `---` line of its file. The packet was assembled as the review prompt, then `=== OUTPUT A ===` + A, `=== OUTPUT B ===` + B, `=== OUTPUT C ===` + C:

- 76,435 characters; SHA-256 e176f2b5f7a76dcc434d02838c5c149ee7b53c17d65fa834303adb7c81a4123b
- Every reviewer receives the same packet, including its own answer, in a new chat.
- The key above was not shown to any reviewer.

## Caveats (read before using the results)

1. **Claude's baseline is personalized.** The account's custom instructions (a "Mashnu AI CTO" profile) still applied in incognito. The answer is titled "Mashnu AI…" and follows that profile's preferred stack. It is not a neutral baseline.
2. **Default models only.** Each product's preselected model was used: Copilot "Auto", Gemini "Neon", Claude "Haiku 5.5". A stronger model in any product could answer differently.
3. **Web retrieval differed.** Copilot and Gemini cited live pages. Claude said it retrieved nothing and marked every URL as unverified.
4. **Captures are rendered text.** Tables lost markdown formatting, and Copilot's citation chips appear as "irs +1". The wording is otherwise verbatim.
5. **No model is a legal authority.** Agreement between models is not validation. The checks below were made against primary sources.

## Claims checked against primary sources (14 December 2026)

| Claim | Made by | Result | Source |
|---|---|---|---|
| Only guidance published in the Internal Revenue Bulletin has precedential value; FAQs are not precedential | Copilot, Gemini, Claude (in substance) | **Verified** | [IRS reliance overview](https://www.irs.gov/newsroom/general-overview-of-taxpayer-reliance-on-guidance-published-in-the-internal-revenue-bulletin-and-faqs) |
| Reasonable reliance on FAQs or informal guidance counts toward reasonable-cause penalty relief (Treas. Reg. § 1.6664-4(b)) | Gemini (via fact-sheet FAQs) | **Verified**, and broader than Gemini stated: it also applies to forms, instructions, publications and web pages | same page |
| FAQs in a Fact Sheet linked to an IRS news release are authority for the substantial-authority exception (Treas. Reg. § 1.6662-4(d)) | Gemini | **Verified** | same page |
| "FAQs … may not be relied on … unless published in the IRB or otherwise designated" | Copilot | **Incomplete**: omits the penalty-relief reliance described above | same page |
| Fabric IQ ontology is in preview | Gemini | **Verified** (page dated 2026-10-16) | [Microsoft Learn — What is ontology (preview)?](https://learn.microsoft.com/en-us/fabric/iq/ontology/overview) |
| Fabric IQ ontology has "no built-in item versioning" | Gemini | **Contradicted**: the overview says users can "create named versions" | same page |
| Fabric IQ Graph has no Decimal support | Gemini | **Not verified**: not on the overview page; needs the limitations page or a tenant test | — |
| MeF schemas and business rules are distributed through e-Services / Secure Object Repository and need a registered account | Copilot, Gemini; Claude says "mixed" | **Not re-verified in this run**; consistent across all three | [IRS MeF schemas and business rules](https://www.irs.gov/e-file-providers/modernized-e-file-mef-schemas-and-business-rules) |
| Form 1040 line 9 and 11a arithmetic | (DragData engine) | **Verified** against the 2024 and 2025 forms | see `docs/SUPPORTED_SCOPE_FORM1040.md` |

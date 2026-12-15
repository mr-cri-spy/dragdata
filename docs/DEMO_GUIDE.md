# Demo guide

## What this demo proves

The browser UI has two views:

1. **2025 package map:** a sanitised graph of the 17 input-document categories and 18 output forms, plus tax concepts, selected 2025 field versions, IRS source references and missing-evidence nodes. Edges are marked as candidate, conditional or source-reviewed. It is a research map, not a completed tax return.
2. **Time-aware calculation demo:** a synthetic example with versioned source fields, evidence states, calculation runs, rule versions, IRS source references and output fields. The calculation is deterministic for a fixed case and knowledge state; it is not a tax-liability engine or a filing-ready return.

## Run locally from a clean checkout

Python 3.11+ is required.

```bash
git clone https://github.com/mr-cri-spy/dragdata.git
cd dragdata
python -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -e ".[dev]"
pytest -q
python -m dragdata.foundry_export --out /tmp/dragdata-foundry-export
python -m dragdata.foundry_preflight --dir /tmp/dragdata-foundry-export
uvicorn dragdata.api:app --host 127.0.0.1 --port 8000
```

Open http://127.0.0.1:8000 for the interactive graph explorer and http://127.0.0.1:8000/docs for the API. The export and preflight use synthetic/IRS-public data only. Do not point the public demo at private taxpayer documents.

## Reviewer journey: source → evidence → calculation → rule version → output

Use the synthetic W-2 box 1 source. These calls exercise the same path exposed by the API and covered by the reviewer-journey integration test.

1. **Trace the source downstream**:

   ```bash
   curl -fsS "http://127.0.0.1:8000/v2/lineage/src:w2:box1?tax_year=2025&direction=downstream"
   ```

   Confirm the trace starts at `src:w2:box1`, passes through `calc:wages`, identifies rule version `wages@2025`, includes an IRS source URL, and reaches the downstream Form 1040 taxable-income field. The graph trace reports the lineage and rule metadata; it does not expose any private taxpayer values.

2. **Inspect evidence and the calculation run**:

   ```bash
   curl -fsS "http://127.0.0.1:8000/v2/calculate/synthetic?tax_year=2025"
   ```

   In the response, find `evidence_register` for `src:w2:box1` (expected status: `PROVIDED`), the `wages` calculation run (rule version `wages@2025`), and output `out:1040:wages` (synthetic result: `200000`, printed line `1a`). This is a sum of two fictional W-2 values, not a tax liability calculation.

3. **Demonstrate missing-evidence behavior**:

   ```bash
   curl -fsS "http://127.0.0.1:8000/v2/calculate/synthetic?tax_year=2025&drop=src:evidence:state-local-taxes"
   ```

   Confirm the SALT evidence is listed as missing and dependent calculations are blocked rather than treating the missing amount as zero. Unrelated branches may still compute.

4. **Compare tax-year lineage**:

   ```bash
   curl -fsS "http://127.0.0.1:8000/v2/compare/src:evidence:state-local-taxes?years=2024&years=2025"
   ```

   Inspect rule and parameter changes between the two years. The comparison is limited to the catalogue's encoded scope.

5. **Check temporal history and printed-line identity**:

   ```bash
   curl -fsS "http://127.0.0.1:8000/v2/history/param:std-deduction-mfj"
   curl -fsS "http://127.0.0.1:8000/v2/resolve-line?form=1040&line=13a&tax_year=2025"
   ```

   The history endpoint lists recorded versions. The resolver identifies the logical field represented by a printed line in the selected tax year.

## Package-map walkthrough

1. Open the 2025 package map and point out that the sample inventory is represented without exposing taxpayer values.
2. Select Form 1040 line 7a and trace backwards through Schedule D and Form 8949 to the 1099-B source-document category and IRS instruction references.
3. Select Form 1040 line 2b or 3b to show the interest and dividend paths.
4. Select Schedule 1 line 13 to show the Form 8889 HSA deduction path.
5. Select Form 1040 line 13a to show the Form 8995 QBI path.
6. Select Form 1040 line 23 to show the Schedule 2 additional-tax paths.
7. Select a K-1 path and explain why box/code, basis, at-risk and passive-activity checks must happen before reporting.
8. Show evidence-needed nodes for care expenses, dependents, preparer due diligence and HSA distributions.

## What the package map does not claim

- It does not state that every input document contributes a deductible or taxable amount.
- It does not encode every IRS exception, limitation, carryforward or election.
- It does not claim that every candidate path has been reconciled to the sample's actual output package.
- It does not replace a tax preparer's judgment or review.

## Synthetic calculation example

Two fictional W-2 box 1 values, 120000 and 80000 USD, are aggregated to 200000 USD. This is arithmetic over fictional values, not a tax liability calculation.

## Acceptance boundary

A passing local test suite and a successful synthetic preflight demonstrate only the configured repository checks. They do not establish complete IRS rule coverage, production tax correctness, qualified tax review, a live Foundry deployment, durable persistence, production security, or approval to process private taxpayer data.

## Scripted reviewer run (recommended)

With the server running, `python scripts/reviewer_demo.py` performs and checks every step, including synthetic W-2 registration, the correction replay, output-to-document tracing (one SUPPORTED and one BLOCKED output), the Foundry specification status and three negative cases. It exits non-zero if any expectation fails. [DEMO_TRANSCRIPT.md](DEMO_TRANSCRIPT.md) is a recorded run, and `tests/test_reviewer_demo_script.py` runs the same expectations in CI.

To check a hosted synthetic demo instead of a local server, pass its address, for example `python scripts/reviewer_demo.py --base https://dragdata-demo-5b2y.onrender.com`. A free instance that has been idle can take about a minute to wake.

## Presenting to the technical reviewer (about 15 minutes)

1. Open with scope: a lineage and temporal-knowledge prototype on synthetic and IRS-public data. Not tax software, not deployed to Foundry.
2. Run the script, pausing at steps 2-3 (evidence), 5-6 (lineage), 10 (year comparison), 11 (missing evidence) and 12 (correction).
3. For step 12, say plainly that the two values are published IRS figures and the two record times are simulated.
4. In the browser, lead with the "Time-aware lineage (v2)" panel at the bottom. The package map above it is dense and is a research map.
5. Close with the limitations below and the open items in the acceptance checklist.

## Known limitations

- In-memory catalogue: no durable store and no calculation run history. A result is reproduced by rerunning the same case with the same `as_of`.
- Rule formulas are Python functions beside formula text in the graph. A superseded *parameter* changes results; a superseded *formula text* would not.
- Valid time is whole tax years; mid-year effective dates are not supported.
- MFJ only. The SALT phase-out uses AGI where the IRS uses modified AGI (equal for the synthetic case).
- 2026 holds printed-line identities only, so it has no calculations.
- `private_reconciled` statuses come from a local check that a reviewer cannot reproduce from this repository.
- The browser page loads D3 from `cdn.jsdelivr.net`, so the graph needs internet access. The API and script do not.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `requires a different Python` | Use Python 3.11 or newer |
| `Cannot reach http://127.0.0.1:8000` | Start the server, or pass `--base` |
| Port already in use | `uvicorn ... --port 8765` and `--base http://127.0.0.1:8765` |
| 422 "No calculation rules ... recorded as of" | `as_of` predates `2026-12-15T11:27:28Z`, when the catalogue was recorded; earlier states are not retained |
| Graph area blank | D3 CDN blocked; use the v2 panel or the API |
| Preflight `BLOCKED` | Re-run the exporter into an empty folder |

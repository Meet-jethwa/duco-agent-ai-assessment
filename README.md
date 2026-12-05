# DuCO-Agent

DuCO-Agent processes medical bills and diagnostic reports, coordinates dual health insurance claims under IRDAI guidelines, calculates out-of-pocket costs across policy scenarios, and drafts claim letters for patient review.

## Architecture

```mermaid
flowchart LR
  IN["inputs/ (PNG, PDF, JPG, TXT)"] --> EXT["intake.extract + validate"]
  EXT -->|conflict| STOP["Stop before drafting"]
  EXT -->|valid claims| LOOP["agent.solve (max 20 steps)"]
  LLM["llm.ask_json (Gemini REST / cache/)"] <--> EXT
  LLM <--> LOOP
  LOOP <--> SENS["sensitivity.analyse + cob.calculate_cob"]
  LOOP --> OUT["outputs.build + outputs.check gate"]
  OUT --> FILES["outputs/ (summary, letters, cost_flow, briefing.mp3, trace.json)"]
```

## Setup & Usage

Install dependencies and run tests:

```bash
pip install -r requirements.txt
python -m unittest
```

Run with committed Gemini replay cache (no API key needed):

```bash
python agent.py --replay --unknown
python agent.py --replay --answer cob_method=standard --answer cut_29881=False --answer opd_physio_covered=True --answer order=textbook
python agent.py --replay --answer cob_method=standard --unknown
python agent.py --replay --inputs inputs_conflict --unknown
```

Run fully offline with hand-written fixtures (`fixtures/*.json`) and a deterministic rule-based planner:

```bash
python agent.py --offline --unknown
python agent.py --offline --inputs inputs_conflict --unknown
```

Optional `--answer` overrides (`cob_method`, `cut_29881`, `opd_physio_covered`, `order`):

```bash
python agent.py --offline --answer cob_method=standard --answer cut_29881=False --answer opd_physio_covered=True --answer order=textbook
```

Run live with the Gemini API (writes responses to `cache/` for future `--replay` runs):

```bash
# Set GEMINI_API_KEY and MODEL in your shell or .env
python agent.py
```

## Project Structure

- `cob.py`: Deterministic coordination-of-benefits math, deductible ledger tracking, and bill reconciliation using `Decimal`.
- `intake.py`: Multi-modal extraction, second isolated image read, bundled sample hash check for `--offline`, full-name plan member checks, cross-document validation, and `pt`/`surgery` claim building.
- `agent.py`: Tool-calling agent loop, dynamic `plans.json` planner prompt choices, strict CLI answer parsing, error recovery, and `finish` validation gate.
- `sensitivity.py`: Evaluates all combinations of open policy assumptions and ranks questions by rupee impact.
- `outputs.py`: Generates the summary (answering extracted family questions), `breakdown.md` deductibles/coinsurance table, insurer draft letters, Mermaid cost-flow table, audio script, and checklist, then verifies figures, shares, quotes, and Mermaid syntax.
- `llm.py`: Gemini REST client with content-and-model-hashed disk caching in `cache/` for `--replay`.
- `make_inputs.py`: Generates synthetic bills, MRI PDF, and user query fixtures for testing.
- `plans.json`: Mock policy configurations (`Plan A` and `Plan B`) and full covered member names (invented terms for assessment only).

## Scope & Assumptions

- **Covered family and procedure scope:** Patients and the query speaker must match full member names in `plans.json` (currently `Priya Sen` and `Aarav Sen`), and MRI/estimate patients must match. Supported procedures are knee surgery CPT `29888`/`29881` (requiring matching ACL tear / medial meniscus tear on MRI) and physiotherapy (`97161`/`97110`); any other CPT stops with `"needs human review"`.
- **Second isolated image read (`--replay` and live):** Each image (`priya_pt_invoice.png`, `surgeon_estimate.jpg`) is also sent alone to `ask_json` with no other files or prior facts, then compared after normalising case, `Rs`, commas, and `knee`. This catches missed lines, dropped totals, blank values, or cross-call drift between multi-file and single-image reads (stopping immediately without retrying), but cannot catch systematic misreads where the same model misreads the same image the same way both times.
- **Rule-based replay fallback vs `--offline`:** Under `--replay`, a missing extraction or isolated image cache (`CacheMiss`) stops immediately, and non-`CacheMiss` planner errors fail normally. Only a planner `CacheMiss` on an unrecorded post-intake branching state switches to `offline_planner` for the rest of that run; those fallback steps in `trace.json` are tagged `"planner": "rule-based fallback (unrecorded replay state)"` (noted in `summary.md`) and are deterministic rules, not model decisions. `--offline` accepts only the exact bundled sample file hashes (`inputs/` or `inputs_conflict/`) using hand-written JSON fixtures in `fixtures/` rather than model outputs.
- **Invented plan terms:** All policy terms in `plans.json` (`INVENTED PLAN TERMS FOR ASSESSMENT ONLY — NOT REAL POLICY DATA`) and sample records in `inputs/` are synthetic mock data, not real insurance contracts.
- Sum insured limits, room-rent caps, waiting periods, policy exclusions, network status, and hospital package tariffs are not modelled.
- Disallowed surgical fees under multiple-procedure reductions are assumed to be balance-billed to the patient unless written off.
- Claims are grouped by calendar year for annual deductible tracking.

<div align="center">

<!-- AU Bank Institutional Header -->
<img src="https://img.shields.io/badge/AU%20SMALL%20FINANCE%20BANK-DCM%20%2F%20ECM%20UNDERWRITING-42265E?style=for-the-badge&labelColor=09090D" alt="AU Small Finance Bank" />
<img src="https://img.shields.io/badge/UC2-IPO%20APPRAISAL%20AUTOMATION-EC691F?style=for-the-badge&labelColor=09090D" alt="UC2 IPO Appraisal Automation" />

# AU NIRNAY
### Institutional IPO Appraisal, Financial Modeling & Governance Terminal

*Deterministic `Decimal` financial engineering, dual-parser PDF bounding-box lineage, Headless LibreOffice formula parity, RBI 2025 CME & SEBI Nov 2025 compliance, and 4-Eyes auditability — built for AU Bank's Capital Markets workflow.*

<br />

[![Live Workbench](https://img.shields.io/badge/LIVE%20TERMINAL-OPEN%20WORKBENCH-EC691F?style=for-the-badge&logo=vercel&logoColor=white)](https://au-nirnay.vercel.app/)
[![API Docs](https://img.shields.io/badge/FASTAPI%20SWAGGER-LIVE%20OPENAPI-42265E?style=for-the-badge&logo=fastapi&logoColor=white)](https://au-nirnay-api.onrender.com/docs)

<br />

![Extraction Accuracy](https://img.shields.io/badge/Gold%20Strict%20Exact-100.00%25%20(57%2F57)-10B981?style=flat-square&labelColor=111117)
![Peer Matrix](https://img.shields.io/badge/Peer%20Matrix%20Strict-25%2F25%20Cells-10B981?style=flat-square&labelColor=111117)
![LibreOffice Parity](https://img.shields.io/badge/LibreOffice%20Parity-29%2F29%20Exact%20(%7C%CE%94%7C%20%3C%201e--6)-10B981?style=flat-square&labelColor=111117)
![Test Suite](https://img.shields.io/badge/Governance%20Pytest-25%2F25%20Passing-7C4DFF?style=flat-square&labelColor=111117)
![Audit Chain](https://img.shields.io/badge/SHA--256%20Ledger-250%2F250%20Intact-EC691F?style=flat-square&labelColor=111117)
![Cycle Time](https://img.shields.io/badge/Modelled%20Draft%20Reduction-93.24%25%20(81.03s%20Auto)-42265E?style=flat-square&labelColor=111117)
![Governance](https://img.shields.io/badge/Governance-Zero%20Auto--Decisions-EC691F?style=flat-square&labelColor=111117)

<br />

**[The Problem](#-1-the-problem-why-generic-ai-fails-ipo-underwriting)** · **[Tonbo Forensic Catch](#-2-reference-case-what-au-nirnay-caught-in-tonbo-imaging)** · **[UC2 Rubric Alignment](#-3-11-uc2-specification--evaluation-rubric-matrix)** · **[Architecture](#-4-system-architecture--engineering-guarantees)** · **[Workbench Tour](#-5-always-dark-au-bank-terminal-tour)** · **[Deliverables](#-6-generated-institutional-deliverables)** · **[Quickstart](#-8-local-quickstart--verification)**

</div>

---

## 1. The Problem: Why Generic AI Fails IPO Underwriting

Appraising an Indian IPO inside a regulated bank is not a summarization exercise — it is a **fiduciary, precision-critical workflow**. AU Bank's Debt Capital Markets (DCM) analysts manually dissect 500+ page Red Herring Prospectuses (RHPs), reconcile silent revisions between the DRHP and final RHP, audit 40+ row Anchor Intimation Letters, verify scanned Investment Policy clauses and Price Band advertisements, test RBI Capital Market Exposure (CME) limits, and compile an Investment Committee (IC) Note under strict 4-Eyes sign-off.

**Throwing a 554-page PDF into a generic LLM breaks down immediately in institutional banking:**
- **Silent Arithmetic Hallucinations:** LLMs round intermediate numbers, mix `Consolidated` and `Standalone` periods across fiscal years, divide by negative stub earnings instead of masking to `NM`, and produce ratios that fail Excel reconciliation.
- **Unverifiable Citations:** Prose summaries cannot prove *which exact cell on which printed vs. PDF page* produced a number when an IC Chair challenges a valuation multiple.
- **Hidden Cross-Filing Drift:** Reading only the final RHP misses material downward revisions (e.g., silent Offer-for-Sale cuts or shrinking order books) between the DRHP and RHP.
- **Regulatory & Governance Blindness:** Generic assistants cheerfully answer *"Should we bid?"* instead of enforcing **Zero Auto-Decisions**, fail-closed missing-data blocks, confidentiality redaction, and Maker/Checker segregation.

> **AU Nirnay's Core Design Principle:**
> **Extract deterministically. Calculate on unrounded `Decimal` math verified by Headless LibreOffice. Enforce policy-as-code. Cite every fact to its exact PDF bounding box. Audit every AI sentence through a numeric Claim Verifier. Leave every fiduciary investment decision strictly to human bankers.**

---

## 2. Reference Case: What AU Nirnay Caught in Tonbo Imaging (`TONBO-2026`)

On the surface, **Tonbo Imaging India Limited** presents an attractive defense-tech growth story with **₹50.90 Cr** FY26 Restated PAT. Within **23.18 seconds**, AU Nirnay's deterministic engine surfaced the exact institutional risks an Investment Committee must interrogate before committing capital:

| Diligence Dimension | Surface Headline | What AU Nirnay Exposes Automatically | Source Lineage |
| :--- | :--- | :--- | :--- |
| **Earnings-to-Cash Divergence** | `₹50.90 Cr` FY26 PAT | **`-1.24x` OCF / PAT ratio** (`-₹63.20 Cr` Operating Cash Flow vs. `+₹50.90 Cr` PAT) accompanied by **`406.4` Net Working Capital days** | RHP p.333–336 (`M-21`, `M-19`) |
| **Silent DRHP → RHP Drift** | Final RHP Offer Structure | **`-32.69%` Offer-for-Sale cut** (`18.09M → 12.17M` shares) and **`-11.18%` Order Book contraction** (`₹314.14 Cr → ₹279.02 Cr`) between Aug DRHP & Oct 10 RHP | Dual-Filing Diff (`DRHP` vs. `RHP`) |
| **Valuation & Stub Earnings Guard** | `₹665 – ₹700` Price Band | **`78.83x` Cap P/E** (`-6.1%` discount vs. `83.92x` peer median across 5 listed defense peers), **`100% OFS`** (zero primary growth capital), and negative Q1 FY27 stub EPS (`-₹3.20`, masked to **`NM`**) | Basis for Offer Price & P&L (`M-09`, `M-11`) |
| **SEBI Nov 2025 Anchor Overhang** | `₹255.36 Cr` Anchor Book | Audited all **43 Anchor rows**: **`57.72%` Domestic MF** (`≥ 33.33%` floor: PASS), **`7.83%` Domestic Life Insurers** (`2,85,810` shares, `₹20.01 Cr` — `≥ 6.67%` floor: PASS), plus **`₹43.98 Cr` Day-30 FPI lock-in supply overhang** | BSE Anchor Intimation Letter (`14-Oct-2026`) |
| **Multi-Issuer Generalization** | Zero Hardcoding | Ships with a second full 3-filing issuer (**Apex Precision Aero Ltd., `APEX-AERO-2026`**) plus Mainboard/SME profile switching and automatic `₹ Lakhs` / `₹ Mn` / `₹ Cr` unit normalization | Live Deal Switcher + `eval/` Benchmark |

---

## 3. 1:1 UC2 Specification & Evaluation Rubric Matrix

### A. Evaluation Criteria Scorecard (100% Rubric Coverage)

| Evaluation Area | Rubric Weight | Acceptance Indicator | Verified AU Nirnay Result | Proof & Artifact |
| :--- | :---: | :--- | :--- | :--- |
| **Extraction Accuracy** | **20%** | `≥ 95%` accuracy for mandatory fields | **100.00% (57/57)** Strict Exact (`\|Δ\| = 0`) · **100.00% (57/57)** dup-penalized Precision/Recall · **25/25** Peer Matrix cells · **47** OCR items (`avg s_ocr = 0.9981`) | `eval/eval_gold_50fields.py` |
| **Numerical Accuracy** | **20%** | `100%` formula-driven accuracy | **29 / 29** Excel formulas verified via Headless LibreOffice (`\|Δ\| < 1e-6`) + `0.000 Cr` BS & CF tie-outs | `backend/phase2_engine.py` |
| **Source Traceability** | **15%** | `100%` of material facts linked to source/page | **100.00%** dual-page citations (`printed_page` + `pdf_page`) + PyMuPDF bounding-box viewer + **6-Hop Relational Evidence Graph** (`479` links) | Screen 1 `PdfSourceViewer.tsx` + `backend/evidence_graph.py` |
| **Policy Compliance** | **15%** | All applicable limits tested; breaches & uncertainty flagged | **Single Authoritative Policy Engine** (`au_treasury_engine.py` + `bank_desk.py`): **19 Mainboard / 6 SME rules**, structured rating outlook, mixed-basis flag, **RBI 2025 CME** (`AU SFB` / `Universal Bank`), cross-deal desk headroom | `config/policy_rules.yaml` + Screen 4 |
| **Output Completeness** | **10%** | `≥ 90%` standard note sections populated | **9 / 9** analytical IC Note sections populated with **WACA + Board tables** & 3 charts; **Section 10 kept strictly blank** | `Tonbo_IC_Note_v1.0.pdf` / `.docx` |
| **Productivity** | **10%** | `≥ 60%` reduction in first-draft prep time | **36.76s** v1.0 compile (`81.03s` full fresh benchmark); **93.24% Projected First-Draft Time Reduction (Modelled)** (`26.35 min` vs. `390.0 min` manual baseline + `25.0 min` human review) | `eval/benchmark_report.md` |
| **Usability & Auditability** | **10%** | Correct, approve, regenerate & inspect version history | Signed **HS256 JWT** auth, `AUDITOR_READONLY` `[REDACTED]` masking, 4-Eyes Vault (`HTTP 409`), **250 / 250** intact SHA-256 chain, **25 / 25** pytest | `tests/test_au_nirnay.py` (`25/25`) |
| **Multi-Issuer Validation** | **Bonus** | Zero-hardcode generalization | **2 Genuine 2026 Public SEBI RHPs**: `Sonaselection_India_RHP_Sep2026.pdf` (`80` fields, `9` directors, `29/29` parity, `ZeroTonboLeak=True`) & `SMR_Jewels_SME_RHP_Lakhs_May2026.pdf` (`4` peers, `2` directors, `27/29` parity, `ZeroTonboLeak=True`) + **Synthetic Multi-Issuer Regression Fixture** (`Apex_Precision_Aero_RHP.pdf`, `102` fields, `29/29` parity) + `10/10` Synthetic-Document Boundary Stress Tests | `eval/real_sebi_rhp_report.json` + `eval/benchmark_report.md` |

---

### B. Full Mapping to UC2 Tasks (Tasks 1–6) & 7-Stage MVP Journey

| UC2 Task / Stage | Specification Mandate | AU Nirnay Implementation |
| :--- | :--- | :--- |
| **Task 1 — Document Ingestion & Parsing** *(MVP Stages 1–2)* | Ingest RHP, DRHP, Anchor, redacted Investment Policy, time-stamped public snapshots & output templates; store Doc ID, type, version/date, source owner, confidentiality, SHA-256 checksum & retrieval timestamp; OCR scanned pages | `backend/phase1_run.py`, `backend/doc_parsers.py`, Screen 2 **Drag-and-Drop Data Room** (`PyMuPDF` + `pdfplumber` + `RapidOCR` 250 DPI crop generation + `24h` stale-data flagging) |
| **Task 2 — Field Extraction & Citations** *(MVP Stage 3)* | Extract issuer, issue, financials, ratios, valuation, peers, risks, objects & anchor fields with unit, period, source, page, confidence & validation status; flag critical/non-critical missing without fabricating | `backend/phase1_run.py` + `backend/organizer_parsers.py`, Screen 1 **Extracted Field Registry** (`CRITICAL` / `NON-CRITICAL` filter) + interactive **PDF Bounding-Box Lineage** |
| **Task 3 — Source Validation & Exceptions** *(MVP Stage 3–5)* | Apply strict source hierarchy (`R1 RHP > R2 Exchange > R3 Anchor > R4 Policy > R5 Public Snapshot > R6 Prior Note`); never silently pick a value on conflict; export Exception Report | `backend/arbitrator.py`, `backend/exception_report.py`, Screen 4 **Conflict Arbitrator** & 4-tab `.xlsx` Exception Report |
| **Task 4 — Calculation & Policy Engine** *(MVP Stages 4–5)* | Deterministic unrounded math with formula, inputs, unit, period & lineage; guard `DIV/0`, negative denominators & non-comparable periods; enforce all 7 mandatory AU policy checks + issuer/annual/CME headroom | `backend/phase2_engine.py` + `backend/au_treasury_engine.py` + `backend/bank_desk.py`, `config/policy_rules.yaml`, Headless LibreOffice parity harness, Screen 2 **Live Bid Simulator** & Screen 4 **Policy & RBI 2025 CME Matrix** |
| **Task 5 — IPO Working & IC Note Generation** *(MVP Stage 6)* | Standardised reusable templates for Mainboard & SME IPOs; explicitly tag extracted facts, calculated metrics & AI narrative; mark unavailable/N/A cleanly | `backend/phase2_engine.py` + `backend/au_working_sheet.py` (9-tab `.xlsx` incl. `09_AU_Treasury_Working`), `backend/phase3_ocr_and_ic.py` + `backend/ic_note_au_sections.py` (10-section `.docx`/`.pdf` with `EXT` / `CALC` / `SYNTH` tags), Screen 5 **Editorial IC Note Reader** |
| **Task 6 — Workflow, Versioning & Audit Trail** *(MVP Stage 7)* | Reviewer comments, immutable overrides with rationale, additive versions (`v1.0 → v1.1`), 4-Eyes Maker/Checker approval, confidentiality RBAC & exportable audit log | `backend/api_server.py` + `backend/security.py`, `backend/db.py` + `backend/evidence_graph.py`, Screen 4 **4-Eyes Dual-Key Vault**, Version Diff comparator & SHA-256 Audit Ledger CSV |

---

## 4. System Architecture & Engineering Guarantees

### End-to-End Pipeline & Governance Flow

```mermaid
flowchart TB
    subgraph INGEST["1. Ingestion & Parsing (Zero Fabrication)"]
        A1[Public Filings: RHP · DRHP · Anchor · Price Band Ad]
        A2[Internal / Market: Policy Extract · CME · NSE/BSE Snapshots]
        A1 & A2 --> B1[Dual-Parser Engine: PyMuPDF + pdfplumber]
        A1 & A2 --> B2[RapidOCR 250-DPI Scanned Crop Pipeline]
        B1 & B2 --> B3[Source Hierarchy & Conflict Detector<br/>R1 RHP > R2 Exchange > R3 Anchor > R4 Policy]
    end

    subgraph STORE["2. Normalized Governance Store (SQLite)"]
        C1[(Documents · Extracted Fields · BBoxes · Overrides)]
        C2[(Append-Only SHA-256 Hash-Linked Audit Ledger)]
        B3 --> C1
        B3 --> C2
    end

    subgraph COMPUTE["3. Deterministic Math & Compliance Engine"]
        D1[Unrounded Python Decimal Engine<br/>25 Metrics · NM / Period / Basis Guards]
        D2[Headless LibreOffice Calc Parity Harness<br/>25/25 Formula Match · Δ < 1e-6]
        D3[Policy-as-Code + SEBI Nov 2025 + RBI 2025 CME<br/>AU SFB / Universal Bank Transition]
        C1 --> D1 --> D2
        C1 --> D3
    end

    subgraph SYNTH["4. Claim-Verified AI & Institutional Outputs"]
        E1[Local Qwen2.5-7B / Extractive Engine<br/>+ Numeric Claim Verifier · Zero Unbound Digits]
        E2[9-Tab Excel Model · 10-Sec Word/PDF IC Note<br/>4-Tab Exception Report · SHA-256 Audit CSV]
        D2 & D3 --> E1 --> E2
    end

    subgraph UI["5. Always-Dark AU Bank Terminal (React + FastAPI RBAC)"]
        F1[Deal Tear Sheet · 3-Zone PDF Lineage · Ask RHP Guard<br/>4-Eyes Dual-Key Vault · Auditor Redaction]
        C1 & E2 --> F1
    end
```

---

### Core Engineering Safeguards

1. **Dual-Parser & Fail-Closed Extraction**
   - Digital tables are parsed by both `PyMuPDF` and `pdfplumber` with automatic unit detection (`₹ in Lakhs`, `₹ in Million`, `₹ in Crores`).
   - Scanned pages (Investment Policy extract, Financial Express / Jansatta Price Band Ads) route to `RapidOCR` at 250 DPI and persist cropped PNG verification cards to **Screen 3 (OCR Studio)** for human adjudication.
   - Missing mandatory fields are never fabricated — they surface as `MISSING_INPUT` / `CRITICAL` blockers and halt automated policy sign-off.

2. **Unrounded `Decimal` Arithmetic & Headless LibreOffice Parity (`25/25`)**
   - Every calculation runs on unrounded Python `Decimal` values, writes live Excel formulas (`=SUM(...)`, `=IF(...)`) into `02_Financials` / `03_Valuation` / `04_Anchor` / `06_Policy_CME`, executes **Headless LibreOffice Calc** on the generated workbook, and verifies cell-for-cell numerical equality (`|Δ| < 1e-6`).
   - Hard mathematical guards automatically block `DIV/0`, mask negative P/E denominators to `NM` (`NEG_DENOM_NM`), prevent mixing `Consolidated` and `Standalone` statements (`BASIS_MISMATCH_BLOCKED`), and prevent annualized CAGR distortion on stub quarters (`PERIOD_MISMATCH_BLOCKED`).

3. **All 7 Mandatory AU Bank Policy Checks + RBI 2025 CME Directions**
   - Evaluates every deal deterministically against:
     1. Credit Rating (`≥ BBB- Stable`)
     2. Post-Issue Market Cap (`≥ ₹2,000 Cr`)
     3. Preceding 3-Year Profitability (`FY24, FY25, FY26 PAT > 0`)
     4. Post-Issue Public Free Float (`≥ 10%`)
     5. Bank Equity Holding Cap (`< 1%` of post-issue paid-up capital)
     6. Industry / Group Allotment Concentration (`≤ ₹50 Cr`)
     7. Stop-Loss Governance (`5%` from acquisition price, with Anchor lock-in waiver tracking)
   - Adds **RBI Capital Market Exposure (CME) Directions, 2025** (`40%` Tier 1 Aggregate / `20%` Tier 1 Direct ceilings) with an interactive **`AU SFB` ↔ `AU Universal Bank Transition`** mode toggle, plus issuer & annual headroom calculations.

4. **Claim-Verified AI Synthesis & Hard Zero Auto-Decisions**
   - Both the IC Note synthesizer (`Qwen2.5-7B` via local Ollama) and the **Ask the RHP Citation Copilot** pass every output through a deterministic **Numeric Claim Verifier** that strips any digit not grounded in verified SQLite metrics or retrieved RHP passages.
   - Prompts asking *"Should AU Bank bid?"* or *"Give a recommendation"* trigger `GOVERNANCE_GUARD`, refusing investment advice and redirecting the reviewer to verified risk metrics. **Section 10 of the IC Note** is structurally locked blank for human committee members.

5. **4-Eyes Segregation, Confidentiality RBAC & Data-Loss Prevention**
   - **Maker (`MAKER`):** Ingests filings, logs comments, queues immutable overrides (`v1.0 → v1.1`), runs simulations, and recompiles additive versions.
   - **Checker (`CHECKER`):** Executes independent 4-Eyes sign-off. Self-approval (`Maker == Checker`) is rejected server-side with **`HTTP 409 Conflict`**.
   - **Auditor (`AUDITOR_READONLY`):** Locked to read-only (`HTTP 403` on all write endpoints); `RESTRICTED` documents and internal bank CME balances automatically render as `[REDACTED]`, while the **SHA-256 hash-linked audit ledger** remains fully verifiable.
   - **Cloud Sandbox DLP (`APP_MODE=SANDBOX`):** Blocks `RESTRICTED` file uploads (`HTTP 403`) and ships strictly sanitized public SEBI/BSE filings.

---

## 5. Always-Dark AU Bank Terminal Tour

Engineered exclusively in an **Always-Dark Obsidian & AU Bank institutional palette** (`#09090D` canvas, `#111117` elevated cards, **AU Royal Purple `#42265E`**, **AU Rising-Sun Orange `#EC691F`**, `Plus Jakarta Sans` + `JetBrains Mono` tabular figures):

| Screen / Module | Purpose & Signature Capabilities |
| :--- | :--- |
| **Telemetry Boot Console** | Full-screen dark handshake console polling `/api/v1/health` with live elapsed timer & probe counter so Render Free cold starts feel intentional rather than broken |
| **Global Shell & `Ctrl+K` Palette** | 56px Command Bar, **7-Stage UC2 MVP Flow Bar**, **`Ctrl+K` instant search** across all 25 metrics, policy rules & screens, Role Switcher, and 1-click **Export Pack** |
| **01 · Executive Deal Tear Sheet** | 3-bullet Underwriting Snapshot, 5 KPI cards with micro-sparklines, **Forensic Red-Flag Radar**, **DRHP→RHP Filing Drift**, 3 interactive Recharts graphs (`₹ Cr / % Rev`, `P/E / RoNW`, `Anchor Mix / Day-30 & Day-90 Lock-In`), and an interactive **Price Band Stress-Test Slider** |
| **02 · Financials, Field Registry & PDF Lineage** | **3-Zone Workbench**: Searchable `Metrics (25)` & `Extracted Field Registry (57+)` with `CRITICAL`/`NON-CRITICAL` filters · Center `Metric Inspector` (formula proof, `Prev/Next Input` cycler, immutable override drawer, reviewer notes) · Right **PDF.js Canvas** with live bounding-box highlighting |
| **03 · Data Room & Bid Simulator** | Drag-and-drop upload studio (`Document Type` incl. `Output Template`, `Source Owner`, `Confidentiality`, `Retrieval UTC`), Mainboard/SME switcher, full pipeline compiler, and **Live Bid & Limit Headroom Gauges** (`<1% Cap`, `₹50 Cr Group Cap`) |
| **04 · OCR Verification Studio** | High-contrast checkerboard viewport with `100%–200%` zoom loupe, `s_ocr` / `s_agree` confidence telemetry, and side-by-side **Confirm / Override** logging |
| **05 · Policy, Diff & 4-Eyes Vault** | 4 clean sub-tabs: **Policy & RBI 2025 CME Matrix** (`AU SFB` / `Universal Bank`), **Source Hierarchy Conflict Arbitrator**, **4-Eyes Dual-Key Vault & Version Diff (`v1.0 → v1.1`)**, and **Append-Only SHA-256 Audit Ledger** |
| **06 · Editorial IC Note Reader** | 2-column institutional memo reader with sticky 10-section outline, `EXT` / `CALC` / `SYNTH` provenance badges, per-section Approve/Flag controls, and locked **Section 10 Human Decision Vault** |
| **Ask the RHP — Citation Copilot** | Slide-over drawer with `1,086` SQLite-cached RHP/DRHP pages, `Claim Verifier: 0 Unbound Digits` badge, inline RHP evidence snippet cards with **Jump & Highlight in PDF**, and `GOVERNANCE_GUARD` |

### Visual Preview *(Always-Dark AU Bank Terminal)*

> Save captured dark-mode screenshots into `docs/screenshots/` to display directly below:
> - `docs/screenshots/01_boot_console.png` — *AU Nirnay Cold-Start Telemetry Boot Console*
> - `docs/screenshots/02_tear_sheet.png` — *Tonbo Imaging Tear Sheet, Forensic Red-Flag Radar & Interactive Recharts*
> - `docs/screenshots/03_pdf_lineage_registry.png` — *3-Zone Financials, Field Registry & Highlighted RHP p.336 Bounding Box*
> - `docs/screenshots/04_ask_rhp_guard.png` — *Ask the RHP Citation Copilot & Zero Auto-Decisions Shield*
> - `docs/screenshots/05_policy_4eyes_vault.png` — *RBI 2025 CME Matrix & 4-Eyes Dual-Key Approval Vault*

---

## 6. Generated Institutional Deliverables

Every compiled version (`v1.0`, `v1.1`, …) generates a complete, immutable **4-artifact Appraisal Pack** (exportable via the top-right **Export** menu or built locally into `submission_pack/`):

| Deliverable | Structure & Contents |
| :--- | :--- |
| **`Tonbo_IPO_Working_v1.0.xlsx`** *(9 Tabs)* | `01_Inputs` · `02_Financials` (live formulas) · `03_Peers` · `04_Anchor` · `05_Limits` · `06_Exceptions` · `07_Audit` · `08_Guard_Tests` · `09_AU_Treasury_Working` — verified **29/29** via Headless LibreOffice |
| **`Tonbo_IC_Note_v1.0.pdf` & `.docx`** *(10 Sections)* | 1. Executive Summary · 2. Company & Industry Profile · 3. Issue Details · 4. Financial Analysis (embedded trajectory chart) · 5. Strengths · 6. Key Risks & Forensic Radar · 7. Valuation & Peers (embedded peer chart) · 8. Anchor Assessment (embedded anchor chart) · 9. Policy & CME Compliance · **10. Committee Recommendation & 4-Eyes Sign-Off (Strictly Blank)** |
| **`Tonbo_Exception_Report_v1.0.xlsx`** *(4 Tabs)* | `01_Open_Conflicts` (DRHP→RHP diffs & source rank) · `02_Missing_Stale_Items` · `03_Reviewer_Overrides` · `04_OCR_Verification_Log` |
| **`Tonbo_Audit_Trail_v1.0.csv`** | Complete chronological export of `seq_no`, `action`, `actor_id`, `role`, `version`, `source/page`, `before_value`, `after_value`, `rationale`, `prev_hash`, and `event_hash` |

---

## 7. Cloud Deployment Architecture (Zero-Card Production Stack)

| Layer | Host | Engineering Design |
| :--- | :--- | :--- |
| **Backend API** | **Render Free (Docker)** (`https://au-nirnay-api.onrender.com`) | `Dockerfile` runs Python 3.12 + Headless LibreOffice Calc/Writer + RapidOCR and **pre-bakes both sanitized public `TONBO-2026` (3 filings, `1,086` indexed pages) and `APEX-AERO-2026` during `docker build`**. Keeps runtime well inside Render's 512 MB RAM cap and cuts cold-start boot to seconds. |
| **Frontend Terminal** | **Vercel Free (React 19 + Vite + Tailwind)** | Serves the static Always-Dark bundle globally over CDN; `BootLoader.tsx` polls `/api/v1/health` seamlessly during Render idle spin-ups with zero raw fetch errors. |

---

## 8. Local Quickstart & Verification

### Prerequisites
- **Python 3.11+** (3.12 recommended)
- **Node.js 20+**
- **LibreOffice** (`soffice` on `PATH` for Excel parity & PDF IC Note export)
- *(Optional)* **Ollama** with `qwen2.5:7b` for local GPU prose synthesis

### 1. Backend Setup, Full Compilation & Test Suite

```bash
# Clone & install Python dependencies
git clone https://github.com/Jeswanth-009/AU-Nirnay.git
cd AU-Nirnay
pip install -r requirements.txt

# (Optional) Start local Ollama for Claim-Verified Qwen2.5-7B prose synthesis
ollama serve
ollama pull qwen2.5:7b

# Run end-to-end deterministic pipeline on Tonbo Imaging (TONBO-2026)
python -m backend.pipeline --deal-id TONBO-2026 --version v1.0

# Run 25-case automated governance, 4-Eyes, RBAC, security & AI-guard test suite
pytest -v tests/test_au_nirnay.py

# Run hardened 57-field gold + 25-cell peer + OCR benchmark
python eval/eval_gold_50fields.py

# Run genuine 2026 SEBI RHP validation (eval/real_sebi_rhps/*.pdf)
python eval/run_real_sebi_rhp_validation.py

# Build complete submission_pack/ & clean < 25 MiB release archive
python scripts/build_submission_pack.py
python scripts/build_release_zip.py

# Start FastAPI server (http://127.0.0.1:8000)
uvicorn backend.api_server:app --reload --port 8000
```

### 2. Frontend Setup

```bash
cd frontend
npm install
npm run dev
# Opens Always-Dark AU Nirnay Terminal at http://localhost:5173
```

### 3. Single-Command Pre-Baked Sandbox via Docker

```bash
docker build -t au-nirnay-sandbox .
docker run -p 7860:7860 -e APP_MODE=SANDBOX au-nirnay-sandbox
```

---

## 9. Technical Deep-Dives (Collapsible)

<details>
<summary><strong>Repository Structure</strong> (click to expand)</summary>

```text
AU-Nirnay/
├── backend/
│   ├── api_server.py            # FastAPI JWT RBAC server, CORS/Range PDF streaming, Desk, Evidence Graph & Copilot endpoints
│   ├── security.py              # Pure-stdlib HS256 JWT + PBKDF2-SHA256 auth, token revocation & 50 MB magic-byte upload guard
│   ├── bootstrap_sandbox.py     # Build-time pre-baker for sanitized public TONBO-2026 + APEX-AERO-2026
│   ├── db.py                    # Normalized SQLite schema, SHA-256 hash-linked audit ledger & version snapshots
│   ├── phase1_run.py            # Dual-parser ingestion orchestrator + RapidOCR crop pipeline + WACA/Board persistence
│   ├── doc_parsers.py           # Price Band Ad OCR, CME Summary, Rating Rationale & Snapshot parsers
│   ├── organizer_parsers.py     # NSE Issue Info, Post-Anchor, WACA exit-multiple, Board roster & CRISIL conflict extractors
│   ├── arbitrator.py            # 6-tier source-hierarchy conflict detector & 24h stale-snapshot watermarker
│   ├── financial_guards.py      # 3-state arithmetic (VERIFIED_VALUE / VERIFIED_ZERO / MISSING_INPUT) & DIO/DSO/DPO/CCC
│   ├── phase2_engine.py         # Unrounded Decimal engine + Headless LibreOffice Calc parity + 9-tab Excel builder
│   ├── au_treasury_engine.py    # Single authoritative policy engine (19 Mainboard / 6 SME rules) + TREPS/FD bid simulator
│   ├── au_working_sheet.py      # 09_AU_Treasury_Working Excel tab & institutional print layout polish
│   ├── bank_desk.py             # Persistent SQLite bank-wide capital baseline, multi-deal pipeline & Checker policy verification
│   ├── evidence_graph.py        # 6-hop Relational Evidence Graph (Document -> Field -> Metric -> Policy -> IC -> Approval)
│   ├── forensics.py             # DRHP->RHP Filing Drift, Forensic Red-Flag Radar & SEBI Nov 2025 Anchor Overhang audit
│   ├── phase3_ocr_and_ic.py     # OCR queue builder, Entity-Bound AI Claim Verifier, 10-sec Word/PDF IC Note & LibreOffice PDF
│   ├── ic_note_au_sections.py   # Executive Summary, WACA, Board Governance, Forensic Disclosures & Blank Section 10 builders
│   ├── narrative_extractor.py   # TOC-routed RHP narrative extraction (Qwen2.5-7B + extractive fallback)
│   ├── rhp_copilot.py           # Section-aware hybrid BM25 + semantic cosine + RRF Copilot with abstention & GOVERNANCE_GUARD
│   ├── chart_builder.py         # High-DPI matplotlib charts embedded into Word/PDF IC Notes
│   ├── exception_report.py      # Standalone 4-tab Exception Report (.xlsx & .csv) generator
│   ├── policy_engine.py         # Authoritative policy wrapper delegating to au_treasury_engine
│   └── pipeline.py              # End-to-end CLI compiler
├── config/
│   ├── field_catalog.yaml       # CRITICAL vs. NON_CRITICAL vs. OPTIONAL_ZERO field registry
│   ├── profiles.yaml            # MAINBOARD vs. SME regulatory rule profiles
│   └── policy_rules.yaml        # Configurable AU Bank policy rules + RBI 2025 CME schedules
├── frontend/
│   └── src/
│       ├── App.tsx              # Always-Dark AU Terminal shell, JWT Persona Switcher, 6 screens & Evidence Graph drawer
│       ├── api.ts               # Typed FastAPI client with in-memory Bearer JWT & signed media URLs
│       └── components/
│           ├── BootLoader.tsx         # Full-screen Telemetry Cold-Start Handshake Console
│           ├── CommandPalette.tsx     # Ctrl+K instant metric/rule/screen navigator
│           ├── DealOverview.tsx       # Executive Tear Sheet, Lifecycle Bar, WACA/Board cards, Recharts & Slider
│           ├── AuTreasuryPanel.tsx    # Dual-Track Bid Simulator & Bank-Wide Desk commit controls
│           ├── AuPolicyMatrixPanel.tsx# Policy-as-Code Matrix + Checker policy verification badge
│           ├── PdfSourceViewer.tsx    # PDF.js canvas with highlighted PyMuPDF bounding-box overlay
│           ├── RhpCopilotDrawer.tsx   # Hybrid Citation Copilot drawer with abstention & GOVERNANCE_GUARD
│           └── JudgeTourBar.tsx       # 90-second guided walkthrough bar
├── eval/
│   ├── gold_tonbo_50fields.json          # 57-field human-verified Tonbo gold benchmark
│   ├── eval_gold_50fields.py             # Strict Exact, rounding-tolerant, 25-cell peer & OCR evaluator
│   ├── run_real_sebi_rhp_validation.py   # Genuine 2026 public SEBI RHP multi-issuer validator
│   ├── run_substitute_stress_test.py     # 10/10 Synthetic-Document Boundary Stress Tests
│   └── run_unseen_ipo_and_benchmark.py   # Synthetic multi-issuer regression & runtime benchmark
├── tests/
│   └── test_au_nirnay.py                 # 25-case isolated pytest suite (TC-01–TC-25)
├── scripts/
│   ├── build_submission_pack.py          # Reproducible submission_pack/ packager
│   └── build_release_zip.py              # Clean < 25 MiB release archive builder (AU_Nirnay_Release_v1.0.zip)
├── Dockerfile                            # Non-root appuser pre-baked Sandbox build (Python 3.12 + LibreOffice + RapidOCR)
└── requirements.txt
```

</details>

<details>
<summary><strong>Key REST API Endpoints</strong> (click to expand)</summary>

| Method | Endpoint | Purpose | RBAC / Guard |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/health` | Container readiness & mode telemetry (`SANDBOX` / `LOCAL`) | Public |
| `GET` | `/api/v1/deals` | List all deals with profile, version & policy status | All Roles |
| `POST` | `/api/v1/deals` | Create new Mainboard or SME appraisal workspace | `MAKER` / `CHECKER` |
| `GET` | `/api/v1/deals/{deal_id}/summary` | Full deal payload (metrics, lineage, charts, compliance, audit) | Masks `RESTRICTED` for `AUDITOR_READONLY` |
| `POST` | `/api/v1/deals/{deal_id}/upload` | Ingest & parse filing with SHA-256 checksum & retrieval UTC | Blocks `RESTRICTED` in `SANDBOX` (`403`) |
| `POST` | `/api/v1/deals/{deal_id}/run-pipeline` | Compile Excel, LibreOffice parity, Policy/CME & Word/PDF IC Note | `MAKER` / `CHECKER` |
| `POST` | `/api/v1/deals/{deal_id}/simulate-bid` | Stress-test proposed bid (`₹ Cr`, `QIB`/`Anchor`) against limits | `MAKER` / `CHECKER` |
| `POST` | `/api/v1/deals/{deal_id}/bank-mode` | Switch `AU_SFB` ↔ `AU_UNIVERSAL_TRANSITION` (RBI 2025 CME) | `MAKER` / `CHECKER` |
| `POST` | `/api/v1/deals/{deal_id}/overrides` | Queue immutable field override with mandatory rationale | Preserves original raw source |
| `POST` | `/api/v1/deals/{deal_id}/regenerate` | Recompile additive version (`v1.0 → v1.1`) & compute version diff | `MAKER` / `CHECKER` |
| `POST` | `/api/v1/deals/{deal_id}/approve` | 4-Eyes Checker sign-off & version lock | Rejects self-approval (`HTTP 409`) |
| `POST` | `/api/v1/deals/{deal_id}/copilot` | Grounded RHP Q&A with Claim Verifier & page bounding boxes | `GOVERNANCE_GUARD` blocks Bid advice |
| `GET` | `/api/v1/deals/{deal_id}/download/{artifact}` | Download `excel`, `ic_note_pdf`, `ic_note`, `exceptions`, `audit_csv` | All Roles |

</details>

<details>
<summary><strong>Automated Test Suite Coverage (<code>tests/test_au_nirnay.py</code> — 25/25 Passing)</strong> (click to expand)</summary>

- **Data Integrity & Extraction (`TC-01`–`TC-04`, `TC-11`, `TC-16`–`TC-19`):** Dual-page citation coverage, `0.000 Cr` Balance Sheet & Cash Flow tie-outs, automatic `₹ Lakhs` / `₹ Mn` / `₹ Cr` unit normalization, 3-state fail-closed arithmetic (`MISSING_INPUT` / `VERIFIED_ZERO` / `VERIFIED_VALUE`), and zero Tonbo fallback leakage.
- **Mathematical & Formula Parity (`TC-05`, `TC-12`–`TC-15`):** `29/29` Headless LibreOffice Calc verification, negative-denominator `NM` masking, lot-aligned bid snapping, TREPS/FD 3-day funding math, `25x–200x` pro-rata matrix, `19` Mainboard + `6` SME rules, and `#REF!`-free `09_AU_Treasury_Working`.
- **Governance, Security & Auth (`TC-06`–`TC-10`, `TC-20`–`TC-23`):** Signed HS256 JWT auth + revocation, spoofed header rejection (`HTTP 403`), protected `/crops` & `/download` (`401`), 50 MB magic-byte upload guard (`400`/`413`), Maker self-approval rejection (`409`), `AUDITOR_READONLY` `[REDACTED]` masking, structured rating outlook + mixed-basis profitability + cross-deal bank desk headroom, WACA/Board extraction, and 6-hop Evidence Graph + lifecycle RBAC.
- **AI Guards & Hybrid Copilot (`TC-24`–`TC-25`):** Entity-bound claim verifier rejecting swapped metric values & directional contradictions, plus section-aware BM25 + semantic cosine + RRF Copilot with `ABSTENTION_LOW_RELEVANCE` on out-of-scope queries.

</details>

---

## 10. Technical Note: Known Limitations, Security Controls, Third-Party Disclosures & Productionisation Roadmap

- **Known Limitations:**
  - *Scanned / Image-Only Supplements:* Multi-column scanned Price Band advertisements rely on 200-DPI RapidOCR crops routed to the Screen 3 Maker verification queue before becoming `HUMAN_VERIFIED`.
  - *Live Market Feeds:* Grey Market Premium (`GMP`) and `NSE`/`BSE` subscription trackers are treated as unofficial/non-authoritative (`source_rank = 5`) with explicit timestamps and caveats; they never overwrite RHP/Exchange records.
  - *Local LLM Availability:* Narrative synthesis uses local `Qwen2.5-7B` via Ollama when running locally and deterministically falls back to extractive RHP bullets with numeric Claim Verification in cloud sandbox deployments.
- **Security & Governance Controls:**
  - **4-Eyes Dual-Key Approval:** Maker self-approval is blocked at the API layer (`HTTP 409`), requiring an independent Checker.
  - **Auditor Read-Only & Confidentiality Masking:** `AUDITOR_READONLY` receives `HTTP 403` on all mutating routes and `[REDACTED — RESTRICTED]` masking on internal CME balances and restricted-license documents.
  - **Tamper-Evident Audit Ledger:** Append-only SQLite SHA-256 hash chain (`audit_events`) verified on every load and exportable to CSV.
- **Third-Party & Open-Source Disclosures:**
  - Backend: `FastAPI`, `PyMuPDF`, `pdfplumber`, `RapidOCR` (ONNX Runtime), `openpyxl`, `python-docx`, `matplotlib`, `PyYAML`, `Headless LibreOffice Calc`.
  - Frontend: `React`, `TypeScript`, `Vite`, `Tailwind CSS`, `PDF.js` (`pdfjs-dist`), `Recharts`, `Lucide Icons`.
- **Productionisation Roadmap (Next Enterprise Stage):**
  - Migrate SQLite to **PostgreSQL** with connection pooling and multi-desk row-level concurrency.
  - Anchor SHA-256 audit ledger checkpoints to immutable **S3 Object Lock (WORM)** storage and integrate **Azure AD / OIDC SSO** for bank identity federation.
  - Add server-side **malware/AV scanning** on uploads and conduct a live multi-analyst DCM time-motion study to validate the modelled `93.24%` first-draft time reduction.

---

<div align="center">
  <sub>Built for <strong>AU Small Finance Bank — UC2: AI-Powered IPO Note &amp; Investment Working Automation</strong> · Engineered by <strong>Jeswanth Sai Kancharana</strong></sub>
</div>

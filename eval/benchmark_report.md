# AU Nirnay — Multi-Issuer Regression & Productivity Benchmark

- **Evaluated At (UTC):** `2026-12-18T05:00:18.113798+00:00`

## 1. Synthetic Multi-Issuer Regression Fixture (ZeroTonboLeak)
- **Fixture:** `Apex_Precision_Aero_RHP.pdf` (`SYNTHETIC_MULTI_ISSUER_REGRESSION_FIXTURE`) — 23-page programmatically generated aerospace RHP fixture used for deterministic zero-leak regression testing; genuine public SEBI RHPs are evaluated separately in eval/real_sebi_rhp_report.json.
- **Boundary Stress Suite Label:** `10/10 Synthetic-Document Boundary Stress Tests` (see `eval/run_substitute_stress_test.py`)
- **Fields Extracted:** `102` | **Listed Peers:** `3`
- **LibreOffice Formula Parity:** `29/29`
- **Cash Flow Tie-Out:** `Delta = 0.000 Cr (PASS)`
- **Embedded Charts:** `['financial_trajectory', 'peer_valuation']` | **PDF Exported:** `True`
- **Zero Tonbo Leakage:** `PASS` (leaks=[])
- **Sample Live Metrics:** `{'M-01': '572.00', 'M-02': '156.00', 'M-03': '22.83%', 'M-04': '0.22x', 'M-05': '29.33%', 'M-09': '8.20x', 'M-17': '21.64%', 'M-21': '0.89x'}`

## 2. Timed End-to-End Runtime & Projected First-Draft Time Reduction (554-Page Tonbo RHP Pack)

| Stage | Wall-Clock Time |
|---|---:|
| Phase 1: Multi-PDF Ingest, Dual-Parser Table & Peer Extraction | `56.25 s` |
| Phase 2: Decimal Engine, 9-Tab Excel, LibreOffice Parity (29/29), Exception Report | `5.23 s` |
| Phase 3: Scanned Policy OCR, RHP Narratives, Charts, 10-Section Word + PDF IC Note | `19.56 s` |
| **Deterministic Pipeline Runtime (`use_llm=False`)** | **`81.03 s`** |
| **Full Local GPU Pipeline Runtime (`use_llm=True`, Qwen2.5-7B)** | **`Ollama not running during this run`** |
| Assumed Maker + Checker Human Review (Screens 2–5) | `25.0 min` |
| **Projected First-Draft Time Reduction (Modelled)** | **`26.35 min vs. 390.0 min manual baseline (93.24% modelled reduction)`** |
| **>=60% Productivity Rubric Gate** | **`PASS`** |

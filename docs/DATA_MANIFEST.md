# AU Nirnay — Data Manifest & Provenance Register

All input documents are strictly classified into one of three provenance tiers: `REAL_PUBLIC`, `SYNTHETIC`, or `RESTRICTED_BANK_ONLY`. Restricted bank files are excluded from Git and Docker images.

## 1. Public SEBI / Exchange Filings (`REAL_PUBLIC`)
| File Name | Deal | Type | Notes |
| --- | --- | --- | --- |
| `Tonbo_RHP_10Oct2026.pdf` | `TONBO-2026` | `RHP` | 554 pp, Tier-1 primary filing (Oct 10, 2026) |
| `Tonbo_RHP.pdf` | `TONBO-2026` | `DRHP` | 537 pp, earlier draft filing (Aug 4, 2026) |
| `Tonbo_Anchor_14Oct2026.pdf` | `TONBO-2026` | `ANCHOR_LETTER` | 7 pp, 77 anchor allocation rows |
| `POSTANCHOR_PARAMETERS_TONBO.pdf` | `TONBO-2026` | `EXCHANGE_FILING` | 3 pp, post-anchor book parameters |
| `TIIL_Price Band Ad_FE_12.10.2026.pdf` | `TONBO-2026` | `EXCHANGE_FILING` | 6 pp, scanned Financial Express Price Band Ad |
| `Issue Information - NSE India.pdf` | `TONBO-2026` | `EXCHANGE_FILING` | 6 pp, NSE issue metadata |
| `Sonaselection_India_RHP_Sep2026.pdf` | Validation | `RHP` | Mainboard unseen 2026 validation RHP (local `eval/real_sebi_rhps/`) |
| `SMR_Jewels_SME_RHP_Lakhs_May2026.pdf` | Validation | `RHP` | SME Lakhs unseen 2026 validation RHP (local `eval/real_sebi_rhps/`) |

## 2. Synthetic Regression Fixtures (`SYNTHETIC`)
- `APEX-AERO-2026` multi-filing sandbox fixture generated automatically by `backend/bootstrap_sandbox.py` when the database is empty.
- Isolated temporary SQLite/PDF fixtures constructed inside `tests/test_au_nirnay.py` (`TC-01`–`TC-37`).

## 3. Restricted Bank Documents (`RESTRICTED_BANK_ONLY` — Excluded from Git)
Place locally under `data/tonbo/` (never commit to Git):
- AU Bank Equity / IPO Investment Policy PDF
- RBI / Internal Capital Market Exposure (CME) Summary Report
- Licensed Credit Rating Rationale PDF (e.g., CRISIL)

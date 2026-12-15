# AU Nirnay — Substitute Document End-to-End Stress Test (P-23)

- **Evaluated At (UTC):** `2026-12-15T09:39:02.262161+00:00`
- **Overall Result:** `PASS` (10/10 checks passed)

| Check | Passed | Details |
|---|---|---|
| `baseline_blocked` | PASS | overall_policy=BLOCKED, parity=25/25 |
| `scanned_price_band_ocr` | PASS | extracted_count=4, ocr_crops=2 |
| `cme_pillar3_parse` | PASS | extracted_count=6, license_flag=RESTRICTED_INTERNAL |
| `rating_rationale_license` | PASS | extracted_count=1, license_flag=RESTRICTED_LICENSE |
| `sample_note_blocked` | PASS | primary_evidence_allowed=False, extracted_count=0 |
| `policy_unlocked_to_pass` | PASS | overall_policy=PASS, m10_floor_pe=74.89x, parity=25/25 |
| `portal_conflict_and_stale_ttl` | PASS | portal_conflict_detected=True, stale_exception_id=EX-STALE-SUB-STALE@TONBO-SUB-2026-v1.0 |
| `stale_watermark_stamped` | PASS | excel_03_peers_watermarked=True, word_ic_note_watermarked=True |
| `restricted_license_auditor_block` | PASS | http_status=403 |
| `audit_chain_intact` | PASS | events=18 |

from __future__ import annotations

from typing import Dict

from backend.db import ROOT, ensure_deal, init_all_tables
from backend.phase1_run import ingest_single_document
from backend.phase2_engine import run_phase2
from backend.phase3_ocr_and_ic import run_phase3
from eval.run_unseen_ipo_and_benchmark import build_unseen_ipo_rhp


def bootstrap_if_empty(app_mode: str = "LOCAL") -> Dict[str, str]:
    """
    When running in a fresh container / Hugging Face Space Sandbox with zero ingested documents,
    generates and compiles the self-contained public demo deal (APEX-AERO-2026) so live PDF.js
    BBox highlighting, 25/25 LibreOffice parity, OCR crops, charts, and all 4 downloadable
    deliverables work immediately out-of-the-box.
    """
    conn = init_all_tables()
    doc_cnt = conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
    if doc_cnt > 0:
        conn.close()
        return {"bootstrapped": "false", "reason": f"DB already has {doc_cnt} document(s)"}

    demo_dir = ROOT / "data" / "sandbox_demo"
    demo_dir.mkdir(parents=True, exist_ok=True)
    rhp_pdf = build_unseen_ipo_rhp(demo_dir / "Apex_Precision_Aero_RHP.pdf")

    deal_id = "APEX-AERO-2026"
    ensure_deal(conn, deal_id, "Apex Precision Aero Ltd.", "2026-10-25", "MAINBOARD", "v1.0")
    ingest_single_document(
        conn=conn,
        deal_id=deal_id,
        pdf_path=rhp_pdf,
        version="v1.0",
        doc_id="APEX-DOC-01",
        confidentiality="PUBLIC",
        actor_id="sandbox_bootstrap",
        verbose=False,
    )
    conn.close()

    p2 = run_phase2(deal_id=deal_id, version="v1.0", actor_id="sandbox_bootstrap", verbose=False)
    p3 = run_phase3(deal_id=deal_id, version="v1.0", actor_id="sandbox_bootstrap", use_llm=False, verbose=False)
    return {
        "bootstrapped": "true",
        "mode": app_mode,
        "deal_id": deal_id,
        "parity": f"{p2['parity_passed']}/{p2['parity_total']}",
        "pdf_ready": str(bool(p3.get("pdf_path"))),
    }

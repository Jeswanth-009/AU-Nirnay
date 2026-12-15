from __future__ import annotations

import json
import re
import sqlite3
import sys
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import pymupdf

if str(Path(__file__).resolve().parent.parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.db import append_audit, utc_now_iso
from backend.phase1_run import find_toc_sections, locate_pdf_page_by_printed, read_printed_page_number

OLLAMA_URL = "http://127.0.0.1:11434/api/generate"
OLLAMA_MODEL = "qwen2.5:7b"

# Routed sections to extract from any Indian IPO RHP/DRHP
SECTION_SPECS: List[Dict[str, Any]] = [
    {
        "section_key": "OUR_BUSINESS",
        "toc_key": "OUR_BUSINESS",
        "category": "BUSINESS_AND_STRENGTHS",
        "span_pages": 5,
        "goal": (
            "Extract 3 concise, factual institutional bullet points covering: "
            "(1) core products/services & operating model, (2) customer base/geography/industry positioning, "
            "and (3) key competitive strengths or IP/manufacturing capabilities."
        ),
    },
    {
        "section_key": "OBJECTS_OF_OFFER",
        "toc_key": "OBJECTS_OF_OFFER",
        "category": "OBJECTS_AND_OFFER",
        "span_pages": 3,
        "goal": (
            "Extract 2 concise factual points covering whether the IPO is 100% Offer for Sale or includes a Fresh Issue, "
            "stating explicitly whether the company receives any proceeds and listing primary objects if Fresh Issue."
        ),
    },
    {
        "section_key": "RISK_FACTORS",
        "toc_key": "RISK_FACTORS",
        "category": "KEY_RISKS",
        "span_pages": 5,
        "goal": (
            "Extract 3 high-priority material risk factors from the top risks (e.g. negative operating cash flows, "
            "revenue/customer/geographic concentration, working capital, related-party transactions, or supply chain/export risks)."
        ),
    },
    {
        "section_key": "MDA",
        "toc_key": "MDA",
        "category": "FINANCIAL_DRIVERS",
        "span_pages": 4,
        "goal": (
            "Extract 2 concise factual points summarizing key revenue drivers, margin movements, "
            "or working-capital/cash-flow factors discussed by management."
        ),
    },
    {
        "section_key": "LITIGATION",
        "toc_key": "LITIGATION",
        "category": "LITIGATION_AND_GOVERNANCE",
        "span_pages": 3,
        "goal": (
            "Extract 2 concise factual points summarizing material outstanding litigation counts/amounts "
            "(company, promoters, directors, subsidiaries) or tax/regulatory proceedings disclosed in the summary table."
        ),
    },
]


def _extract_number_tokens(text: str) -> Set[str]:
    raw = re.findall(r"\b\d[\d,]*(?:\.\d+)?\b", text)
    ignore = {"1", "2", "3", "4", "5", "6", "7", "8", "9", "10", "2023", "2024", "2025", "2026", "2027"}
    norm: Set[str] = set()
    for t in raw:
        clean = t.replace(",", "")
        if clean in ignore:
            continue
        norm.add(clean.rstrip("0").rstrip(".") if "." in clean else clean)
    return norm


def verify_fact_against_source(fact_text: str, source_blob: str) -> Tuple[bool, List[str]]:
    """Checks that every non-trivial numeric token in the extracted fact exists verbatim in the routed RHP text."""
    allowed = _extract_number_tokens(source_blob)
    used = _extract_number_tokens(fact_text)
    unbound = sorted(used - allowed)
    return len(unbound) == 0, unbound


def _collect_section_pages(
    doc: pymupdf.Document, toc: Dict[str, int], toc_key: str, span_pages: int, max_chars: int = 6200
) -> Tuple[str, List[Dict[str, Any]]]:
    printed_start = toc.get(toc_key)
    if not printed_start:
        return "", []

    pdf_start = locate_pdf_page_by_printed(doc, printed_start) or (printed_start + 4)
    pages_meta: List[Dict[str, Any]] = []
    chunks: List[str] = []
    total_len = 0

    for pno in range(max(1, pdf_start), min(len(doc), pdf_start + span_pages - 1) + 1):
        page = doc[pno - 1]
        printed = read_printed_page_number(page)
        raw_txt = re.sub(r"[ \t]+", " ", page.get_text("text")).strip()
        if not raw_txt:
            continue
        tag = f"[Printed p.{printed or 'N/A'} | PDF p.{pno}]"
        piece = f"{tag}\n{raw_txt}\n"
        if total_len + len(piece) > max_chars:
            remaining = max(0, max_chars - total_len)
            if remaining > 350:
                chunks.append(piece[:remaining])
                pages_meta.append({"pdf_page": pno, "printed_page": str(printed) if printed else None, "text": raw_txt})
            break
        chunks.append(piece)
        pages_meta.append({"pdf_page": pno, "printed_page": str(printed) if printed else None, "text": raw_txt})
        total_len += len(piece)

    return "\n".join(chunks), pages_meta


def _call_ollama_json(section_key: str, goal: str, excerpt: str) -> Tuple[Optional[List[Dict[str, Any]]], str]:
    prompt = (
        f"You are a factual financial document extractor reading an Indian IPO RHP section: {section_key}.\n"
        f"TASK: {goal}\n"
        "STRICT RULES:\n"
        "1. Use ONLY information explicitly written in the RHP EXCERPT below.\n"
        "2. Copy all numbers, percentages, and amounts EXACTLY as printed; never invent or calculate new numbers.\n"
        "3. Do NOT give any investment opinion or Bid/Do-Not-Bid recommendation.\n"
        "4. Return ONLY a valid JSON array of objects with exact keys: "
        '[{"fact": "1-2 concise factual sentences", "printed_page": "245", "pdf_page": 250}].\n\n'
        f"RHP EXCERPT:\n{excerpt}\n\nJSON ARRAY:"
    )
    body = json.dumps(
        {
            "model": OLLAMA_MODEL,
            "prompt": prompt,
            "stream": False,
            "options": {"temperature": 0.0, "num_predict": 420},
        }
    ).encode("utf-8")

    req = urllib.request.Request(OLLAMA_URL, data=body, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=45) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            raw = (data.get("response") or "").strip()
            # Extract JSON array even if wrapped in markdown fences
            m = re.search(r"\[[\s\S]*\]", raw)
            if not m:
                return None, "OLLAMA_PARSE_FAIL"
            parsed = json.loads(m.group(0))
            if isinstance(parsed, list) and parsed:
                return parsed, "OLLAMA_QWEN2.5_7B"
            return None, "OLLAMA_EMPTY"
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, Exception) as exc:
        return None, f"FALLBACK ({type(exc).__name__})"


def _extractive_fallback(section_key: str, pages_meta: List[Dict[str, Any]], limit: int = 2) -> List[Dict[str, Any]]:
    """Deterministic RHP-grounded fallback when --no-llm is used or Ollama is offline."""
    results: List[Dict[str, Any]] = []
    kw_map = {
        "OUR_BUSINESS": r"we\s+(?:are|design|develop|manufacture|provide)|our\s+(?:company|products|systems|business)",
        "OBJECTS_OF_OFFER": r"offer\s+for\s+sale|not\s+receive\s+any\s+proceeds|objects\s+of\s+the\s+offer|fresh\s+issue",
        "RISK_FACTORS": r"^\d+\.\s+|negative\s+cash\s+flow|adversely\s+affect|depend\s+on|related\s+part",
        "MDA": r"revenue\s+from\s+operations|factors\s+affecting|working\s+capital|margins|order\s+book",
        "LITIGATION": r"criminal|tax|civil|material\s+litigation|proceedings|aggregate\s+amount",
    }
    pat = kw_map.get(section_key, r".+")

    for pm in pages_meta:
        if len(results) >= limit:
            break
        # Collapse line wraps within paragraphs and pick substantive sentences
        clean_blob = re.sub(r"\s+", " ", pm["text"])
        sentences = re.split(r"(?<=[.!?])\s+", clean_blob)
        for sent in sentences:
            s = sent.strip()
            if not (65 <= len(s) <= 320):
                continue
            if re.search(pat, s, re.IGNORECASE):
                if any(s[:40].lower() == r["fact"][:40].lower() for r in results):
                    continue
                results.append(
                    {
                        "fact": s,
                        "printed_page": pm["printed_page"] or "N/A",
                        "pdf_page": pm["pdf_page"],
                    }
                )
                if len(results) >= limit:
                    break
    return results


def extract_rhp_narratives(
    conn: sqlite3.Connection,
    deal_id: str,
    version: str = "v1.0",
    use_llm: bool = True,
    actor_id: str = "SYSTEM",
    verbose: bool = True,
) -> Dict[str, Any]:
    """Routes the latest RHP (or DRHP) TOC sections, runs Qwen2.5-7B JSON extraction + Claim Verifier, saves to SQLite."""
    doc_row = conn.execute(
        """
        SELECT doc_id, file_name, storage_uri, detected_type
        FROM documents
        WHERE deal_id=? AND detected_type IN ('RHP', 'DRHP')
        ORDER BY CASE detected_type WHEN 'RHP' THEN 1 ELSE 2 END, ingestion_ts DESC
        LIMIT 1
        """,
        (deal_id,),
    ).fetchone()

    if not doc_row:
        return {"extracted": 0, "ollama_sections": 0, "fallback_sections": 0, "unverified_dropped": 0}

    pdf_path = Path(doc_row["storage_uri"])
    if not pdf_path.exists():
        return {"extracted": 0, "ollama_sections": 0, "fallback_sections": 0, "unverified_dropped": 0}

    doc = pymupdf.open(pdf_path)
    toc = find_toc_sections(doc)
    now_ts = utc_now_iso()

    conn.execute("DELETE FROM narrative_facts WHERE deal_id=? AND version=?", (deal_id, version))

    stats = {
        "source_doc_id": doc_row["doc_id"],
        "source_file": doc_row["file_name"],
        "extracted": 0,
        "ollama_sections": 0,
        "fallback_sections": 0,
        "unverified_flagged": 0,
    }

    for spec in SECTION_SPECS:
        sec_key = spec["section_key"]
        excerpt, pages_meta = _collect_section_pages(doc, toc, spec["toc_key"], spec["span_pages"])
        if not pages_meta:
            continue

        raw_source_blob = "\n".join(pm["text"] for pm in pages_meta)
        valid_pdf_pages = {pm["pdf_page"]: pm["printed_page"] for pm in pages_meta}
        default_pdf_pg = pages_meta[0]["pdf_page"]
        default_printed_pg = pages_meta[0]["printed_page"]

        items: Optional[List[Dict[str, Any]]] = None
        engine_used = "EXTRACTIVE_FALLBACK"

        if use_llm:
            items, engine_used = _call_ollama_json(sec_key, spec["goal"], excerpt)
            if items and engine_used == "OLLAMA_QWEN2.5_7B":
                stats["ollama_sections"] += 1
            else:
                items = _extractive_fallback(sec_key, pages_meta)
                engine_used = f"EXTRACTIVE_FALLBACK ({engine_used})"
                stats["fallback_sections"] += 1
        else:
            items = _extractive_fallback(sec_key, pages_meta)
            stats["fallback_sections"] += 1

        for it in items or []:
            fact_txt = str(it.get("fact") or "").strip()
            if len(fact_txt) < 25:
                continue

            # Anchor pdf_page strictly within the routed section's actual pages
            try:
                cand_pdf = int(it.get("pdf_page") or default_pdf_pg)
            except (TypeError, ValueError):
                cand_pdf = default_pdf_pg
            if cand_pdf not in valid_pdf_pages:
                cand_pdf = default_pdf_pg
            printed_pg = valid_pdf_pages.get(cand_pdf) or str(it.get("printed_page") or default_printed_pg or "N/A")

            ok, unbound = verify_fact_against_source(fact_txt, raw_source_blob)
            if not ok:
                stats["unverified_flagged"] += 1
                # Strip sentences with unbound numbers so zero hallucinated digits reach the IC Note
                kept_sents = [
                    s.strip()
                    for s in re.split(r"(?<=[.!?])\s+", fact_txt)
                    if s.strip() and verify_fact_against_source(s, raw_source_blob)[0]
                ]
                if not kept_sents:
                    continue
                fact_txt = " ".join(kept_sents)

            conn.execute(
                """
                INSERT INTO narrative_facts
                    (fact_id, deal_id, version, source_doc_id, section_key, fact_category,
                     fact_text, printed_page, pdf_page, engine_used, claim_verified,
                     dropped_claims_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    f"NAR-{uuid.uuid4().hex[:8].upper()}", deal_id, version, doc_row["doc_id"],
                    sec_key, spec["category"], fact_txt, str(printed_pg), cand_pdf,
                    engine_used, 1 if ok else 0, json.dumps(unbound), now_ts,
                ),
            )
            stats["extracted"] += 1

    conn.commit()
    doc.close()

    append_audit(
        conn, deal_id, version, actor_id, "EXTRACT_NARRATIVE", doc_row["doc_id"],
        f"{stats['extracted']} facts (Ollama={stats['ollama_sections']}, Fallback={stats['fallback_sections']})",
        f"Routed RHP narrative extraction across {len(SECTION_SPECS)} sections",
    )

    if verbose:
        print(
            f"[P-06] RHP Narrative Extract: {stats['extracted']} verified facts from {doc_row['file_name']} "
            f"(Ollama={stats['ollama_sections']} | Fallback={stats['fallback_sections']} | UnboundFiltered={stats['unverified_flagged']})"
        )
    return stats

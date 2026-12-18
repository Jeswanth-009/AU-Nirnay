from __future__ import annotations

import json
import re
import sqlite3
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import pymupdf

from backend.db import append_audit, utc_now_iso
from backend.phase1_run import find_toc_sections, locate_pdf_page_by_printed

OLLAMA_URL = "http://127.0.0.1:11434/api/generate"
OLLAMA_MODEL = "qwen2.5:7b"

SECTION_TARGETS: List[Tuple[str, str, str, int]] = [
    ("OUR_BUSINESS", "Business & Products", "business model, core products, manufacturing facilities, R&D capabilities, and customer segments", 4),
    ("OBJECTS_OF_OFFER", "Offer Objects", "offer structure (OFS vs. Fresh Issue), selling shareholders, and exact use of issue proceeds", 3),
    ("RISK_FACTORS", "Key Risks", "top concrete operational, customer concentration, working-capital, supply-chain, or regulatory risks", 4),
    ("MDA", "Financial & MD&A Drivers", "key drivers of revenue, margins, working capital, inventory, and cash flow trends", 4),
    ("LITIGATION", "Outstanding Litigation", "counts and aggregate financial amounts of material tax, civil, criminal, or regulatory proceedings", 4),
]

# Statutory SEBI RHP preamble & disclaimer phrases to reject strictly
BOILERPLATE_PATTERNS: List[str] = [
    r"some\s+of\s+the\s+information\s+in\s+this\s+section",
    r"investors\s+should\s+consult\s+their\s+own\s+advisors",
    r"forward[- ]looking\s+statements",
    r"unless\s+otherwise\s+stated\s+or\s+the\s+context\s+otherwise\s+requires",
    r"in\s+this\s+section,?\s+any\s+reference\s+to",
    r"industry\s+and\s+market\s+data\s+used\s+in\s+this\s+section",
    r"not\s+been\s+independently\s+verified\s+by\s+us",
    r"see\s+[\"“']?(?:risk\s+factors|definitions\s+and\s+abbreviations|certain\s+conventions)",
    r"should\s+be\s+read\s+in\s+conjunction\s+with\s+the\s+section",
    r"average\s+of\s+the\s+absolute\s+value\s+of\s+the\s+profit",
    r"materiality\s+policy\s+adopted\s+by\s+our\s+board",
    r"for\s+further\s+details,?\s+see\s+[\"“']",
    r"the\s+following\s+information\s+is\s+qualified\s+in\s+its\s+entirety",
    r"prospective\s+investors\s+are\s+advised\s+to\s+read",
    r"except\s+as\s+disclosed\s+in\s+this\s+red\s+herring\s+prospectus",
    r"we\s+have\s+included\s+various\s+operational\s+and\s+financial\s+performance\s+indicators",
    r"certain\s+information\s+contained\s+herein\s+has\s+been\s+derived",
    r"this\s+red\s+herring\s+prospectus\s+contains\s+certain",
    r"where\s+the\s+decision\s+in\s+one\s+case\s+is\s+likely\s+to\s+affect",
    r"in\s+accordance\s+with\s+the\s+sebi\s+icdr\s+regulations,?\s+our\s+board",
    r"achieve\s+the\s+benefits\s+of\s+listing\s+the\s+equity\s+shares\s+on\s+the\s+stock\s+exchanges\s+and\s+carry\s+out",
    r"authorise[ds]?\s+its\s+participation\s+in\s+the\s+offer\s+for\s+sale\s+to\s+the\s+extent",
]

SECTION_SIGNAL_KEYWORDS: Dict[str, List[str]] = {
    "OUR_BUSINESS": ["design", "manufactur", "optics", "thermal", "imaging", "defence", "defense", "aerospace", "facility", "r&d", "export", "countries", "customers", "order book", "products", "systems", "sensors", "platforms", "iso", "patents"],
    "OBJECTS_OF_OFFER": ["offer for sale", "fresh issue", "proceeds", "company will not receive", "selling shareholder", "equity shares", "capital expenditure", "repayment", "working capital", "listing", "general corporate"],
    "RISK_FACTORS": ["revenue", "customers", "top", "government", "defence", "working capital", "inventory", "cash flow", "negative", "import", "component", "delay", "tender", "concentration", "export", "margin"],
    "MDA": ["revenue", "ebitda", "margin", "working capital", "cash flow", "inventory", "receivables", "export", "order", "growth", "fiscal", "expenses", "profit"],
    "LITIGATION": ["proceedings", "tax", "criminal", "civil", "amount", "million", "crore", "pending", "statutory", "notices", "directors", "promoters", "claims", "dispute", "cases"],
}


def _extract_nums(text: str) -> Set[str]:
    ignore = {"1", "2", "3", "4", "5", "6", "7", "8", "9", "10", "12", "15", "20", "24", "30", "31", "90", "2021", "2022", "2023", "2024", "2025", "2026", "2027"}
    out: Set[str] = set()
    for tok in re.findall(r"\b\d[\d,]*(?:\.\d+)?\b", text):
        c = tok.replace(",", "")
        if c in ignore:
            continue
        out.add(c.rstrip("0").rstrip(".") if "." in c else c)
    return out


def verify_fact_against_source(fact: str, source_text: str) -> Tuple[bool, List[str]]:
    src_nums = _extract_nums(source_text)
    fact_nums = _extract_nums(fact)
    unbound = sorted(fact_nums - src_nums)
    return len(unbound) == 0, unbound


def verify_entity_bound_fact(
    fact: str,
    source_text: str,
    expected_entity: Optional[str] = None,
    allowed_entity_nums: Optional[Set[str]] = None,
) -> Tuple[bool, List[str]]:
    """Checks both numeric grounding against source_text and optional entity-level number binding."""
    ok, unbound = verify_fact_against_source(fact, source_text)
    if not ok:
        return False, unbound
    if expected_entity and allowed_entity_nums is not None:
        fact_nums = _extract_nums(fact)
        mismatch = sorted(fact_nums - allowed_entity_nums)
        if mismatch:
            return False, [f"ENTITY_MISMATCH:{expected_entity}:{n}" for n in mismatch]
    return True, []


def _clean_page_text(raw: str) -> str:
    lines = []
    for ln in raw.splitlines():
        s = ln.strip()
        if not s:
            continue
        if re.fullmatch(r"\d{1,4}", s):
            continue
        if len(s) < 60 and s.isupper() and not re.search(r"\d", s):
            continue
        lines.append(s)
    text = re.sub(r"\s+", " ", " ".join(lines)).strip()
    text = re.sub(r"^\d{1,4}\s+(?:[A-Z&,\-']+\s+){1,8}", "", text)
    return text


def _is_boilerplate(sent: str) -> bool:
    low = sent.lower()
    if len(sent) < 55 or len(sent) > 360:
        return True
    if sum(1 for ch in sent if ch.isalpha()) < 35:
        return True
    if "...." in sent or sent.count("|") >= 2:
        return True
    for pat in BOILERPLATE_PATTERNS:
        if re.search(pat, low):
            return True
    return False


def _score_sentence(sent: str, section_key: str) -> float:
    low = sent.lower()
    kws = SECTION_SIGNAL_KEYWORDS.get(section_key, [])
    score = sum(2.0 for kw in kws if kw in low)
    if re.search(r"(?:₹|rs\.?|inr)\s*\d|\d+(?:\.\d+)?%|\b\d+\s+(?:countries|customers|facilities|proceedings|cases|years)", low):
        score += 3.5
    if low.startswith(("however,", "further,", "additionally,", "moreover,", "note:", "source:")):
        score -= 1.5
    return score


def _collect_section_pages(
    doc: pymupdf.Document,
    printed_start: int,
    max_pages: int = 4,
) -> List[Tuple[str, int, str]]:
    """Returns list of (printed_page_str, pdf_page_1based, cleaned_text) for up to max_pages."""
    pdf_start = locate_pdf_page_by_printed(doc, printed_start)
    if not pdf_start:
        return []
    out: List[Tuple[str, int, str]] = []
    for offset in range(max_pages):
        pno = pdf_start + offset
        if pno > len(doc):
            break
        raw = doc[pno - 1].get_text("text")
        cleaned = _clean_page_text(raw)
        if len(cleaned) >= 120:
            out.append((str(printed_start + offset), pno, cleaned))
    return out


def _extractive_fallback(
    section_key: str,
    pages: List[Tuple[str, int, str]],
    max_facts: int = 2,
) -> List[Tuple[str, str, int]]:
    """Scores sentences across the section window and picks the highest-substance non-boilerplate facts."""
    scored: List[Tuple[float, str, str, int]] = []
    seen_prefix: Set[str] = set()

    for pr_str, pdf_pno, text in pages:
        sents = [s.strip() for s in re.split(r"(?<=[.!?])\s+", text) if s.strip()]
        for s in sents:
            s_clean = re.sub(r"^(?:\([a-z0-9]+\)|\d+\.)\s+", "", s).strip()
            if _is_boilerplate(s_clean):
                continue
            pref = s_clean[:48].lower()
            if pref in seen_prefix:
                continue
            seen_prefix.add(pref)
            sc = _score_sentence(s_clean, section_key)
            scored.append((sc, s_clean, pr_str, pdf_pno))

    scored.sort(key=lambda x: x[0], reverse=True)
    chosen = scored[:max_facts]
    return [(s, pr, pno) for _, s, pr, pno in chosen]


def _call_ollama_extract(section_label: str, focus: str, text_chunk: str) -> Tuple[List[str], str]:
    prompt = (
        f"You are an institutional Equity Capital Markets analyst extracting facts from an Indian IPO Red Herring Prospectus section: '{section_label}'.\n"
        f"Focus strictly on: {focus}.\n"
        "STRICT RULES:\n"
        "1. Output exactly 2 concise, factual bullet points (one sentence each) grounded ONLY in the excerpt below.\n"
        "2. IGNORE all statutory disclaimers, 'Investors should consult...', materiality definitions, and legal boilerplate.\n"
        "3. Copy all numbers, percentages, and INR amounts verbatim — NEVER invent or recalculate numbers.\n"
        "4. Do NOT output any investment recommendation.\n"
        "5. Return ONLY a JSON array of 2 strings, e.g. [\"Fact 1.\", \"Fact 2.\"].\n\n"
        f"RHP EXCERPT:\n{text_chunk[:4200]}\n\nJSON ARRAY:"
    )
    body = json.dumps({
        "model": OLLAMA_MODEL,
        "prompt": prompt,
        "stream": False,
        "options": {"temperature": 0.0, "num_predict": 240},
    }).encode("utf-8")

    req = urllib.request.Request(OLLAMA_URL, data=body, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=45) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            raw = (data.get("response") or "").strip()
            m = re.search(r"\[.*\]", raw, re.DOTALL)
            if m:
                arr = json.loads(m.group(0))
                if isinstance(arr, list):
                    facts = [str(x).strip() for x in arr if str(x).strip() and not _is_boilerplate(str(x).strip())]
                    if facts:
                        return facts[:2], "OLLAMA_QWEN2.5_7B"
            return [], "OLLAMA_PARSE_FALLBACK"
    except (urllib.error.URLError, TimeoutError, Exception) as exc:
        return [], f"FALLBACK ({type(exc).__name__})"


def extract_rhp_narratives(
    conn: sqlite3.Connection,
    deal_id: str,
    version: str = "v1.0",
    use_llm: bool = True,
    actor_id: str = "SYSTEM",
    verbose: bool = True,
) -> Dict[str, Any]:
    doc_row = conn.execute(
        """
        SELECT doc_id, file_name, storage_uri, detected_type
        FROM documents
        WHERE deal_id = ? AND detected_type IN ('RHP', 'DRHP') AND primary_evidence_allowed = 1
        ORDER BY CASE detected_type WHEN 'RHP' THEN 1 ELSE 2 END, ingestion_ts DESC
        LIMIT 1
        """,
        (deal_id,),
    ).fetchone()
    if not doc_row:
        return {"extracted": 0, "ollama_sections": 0, "fallback_sections": 0, "dropped_claims": 0}

    pdf_path = Path(doc_row["storage_uri"])
    if not pdf_path.exists():
        return {"extracted": 0, "ollama_sections": 0, "fallback_sections": 0, "dropped_claims": 0}

    doc = pymupdf.open(pdf_path)
    toc = find_toc_sections(doc)
    conn.execute("DELETE FROM narrative_facts WHERE deal_id=? AND version=?", (deal_id, version))

    now_ts = utc_now_iso()
    saved = 0
    ollama_secs = 0
    fallback_secs = 0
    dropped_total = 0

    for sec_key, sec_label, focus, max_pgs in SECTION_TARGETS:
        printed_start = toc.get(sec_key)
        if not printed_start:
            continue
        pages = _collect_section_pages(doc, printed_start, max_pages=max_pgs)
        if not pages:
            continue

        clean_chunks = []
        for pr_str, pdf_pno, txt in pages:
            good_sents = [s.strip() for s in re.split(r"(?<=[.!?])\s+", txt) if not _is_boilerplate(s.strip())]
            if good_sents:
                clean_chunks.append(f"[p.{pr_str}] " + " ".join(good_sents))
        combined_text = "\n".join(clean_chunks) if clean_chunks else "\n".join(p[2] for p in pages)
        default_pr, default_pdf = pages[0][0], pages[0][1]

        facts_with_pages: List[Tuple[str, str, int]] = []
        engine_used = "EXTRACTIVE_RANKED"

        if use_llm:
            llm_facts, llm_eng = _call_ollama_extract(sec_label, focus, combined_text)
            if llm_eng == "OLLAMA_QWEN2.5_7B" and llm_facts:
                ollama_secs += 1
                engine_used = llm_eng
                for lf in llm_facts:
                    best_pr, best_pdf = default_pr, default_pdf
                    lf_words = set(re.findall(r"[a-z]{5,}", lf.lower()))
                    best_ov = -1
                    for pr_s, p_no, p_txt in pages:
                        ov = len(lf_words & set(re.findall(r"[a-z]{5,}", p_txt.lower())))
                        if ov > best_ov:
                            best_ov = ov
                            best_pr, best_pdf = pr_s, p_no
                    facts_with_pages.append((lf, best_pr, best_pdf))
            else:
                fallback_secs += 1
                engine_used = f"EXTRACTIVE_RANKED ({llm_eng})"
                facts_with_pages = _extractive_fallback(sec_key, pages, max_facts=2)
        else:
            fallback_secs += 1
            facts_with_pages = _extractive_fallback(sec_key, pages, max_facts=2)

        for f_txt, pr_str, pdf_pno in facts_with_pages:
            ok, unbound = verify_fact_against_source(f_txt, combined_text)
            if not ok:
                dropped_total += 1
                continue
            conn.execute(
                """
                INSERT INTO narrative_facts
                    (fact_id, deal_id, version, source_doc_id, section_key, fact_category,
                     fact_text, printed_page, pdf_page, engine_used, claim_verified,
                     dropped_claims_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    f"NAR-{uuid.uuid4().hex[:8].upper()}",
                    deal_id,
                    version,
                    doc_row["doc_id"],
                    sec_key,
                    sec_label,
                    f_txt,
                    pr_str,
                    pdf_pno,
                    engine_used,
                    1,
                    json.dumps(unbound),
                    now_ts,
                ),
            )
            saved += 1

    conn.commit()
    doc.close()

    append_audit(
        conn, deal_id, version, actor_id, "EXTRACT_NARRATIVES", doc_row["doc_id"],
        f"{saved} verified facts (Ollama={ollama_secs}, RankedFallback={fallback_secs}, Dropped={dropped_total})",
        "Extracted boilerplate-filtered RHP narratives with dual-page citations",
    )
    if verbose:
        print(f"[U-02] RHP Narrative Extract: {saved} clean facts from {doc_row['file_name']} (Ollama={ollama_secs} | RankedFallback={fallback_secs} | UnboundFiltered={dropped_total})")

    return {
        "extracted": saved,
        "ollama_sections": ollama_secs,
        "fallback_sections": fallback_secs,
        "dropped_claims": dropped_total,
    }

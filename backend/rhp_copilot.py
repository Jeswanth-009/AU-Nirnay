from __future__ import annotations

import json
import math
import re
import sqlite3
import time
import urllib.error
import urllib.request
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import pymupdf

from backend.forensics import compute_filing_deltas
from backend.narrative_extractor import (
    OLLAMA_MODEL,
    OLLAMA_URL,
    _clean_page_text,
    _extract_nums,
    _is_boilerplate,
)

STOPWORDS: Set[str] = {
    "what", "why", "how", "when", "where", "which", "who", "whose", "whom",
    "is", "are", "was", "were", "be", "been", "being", "the", "and", "for",
    "in", "on", "at", "by", "to", "of", "as", "an", "or", "do", "did", "does",
    "this", "that", "these", "those", "with", "from", "into", "about", "there",
    "their", "have", "will", "would", "could", "should",
    "company", "issuer", "tonbo", "explain", "summarize", "tell", "give", "show",
    "please", "between", "under", "over", "than", "then", "also", "more", "most",
    "some", "such", "only", "very", "just", "much", "many", "each", "both", "they",
}

RECOMMENDATION_PATTERNS: List[str] = [
    r"\bshould\s+(?:we|au|au\s+bank|the\s+bank|i|one)\s+(?:bid|invest|subscribe|apply|buy|avoid|skip|pass)\b",
    r"\b(?:buy|subscribe|avoid|bid)\s+or\s+(?:not|avoid|skip|pass|sell)\b",
    r"\b(?:give|provide|what\s+is\s+your)\s+(?:a\s+)?(?:recommendation|verdict|call|rating)\b",
    r"\bis\s+(?:this|it)\s+(?:a\s+)?(?:good|bad|worth|attractive|safe)\s+(?:ipo|investment|buy|bid)\b",
    r"\brecommend\s+(?:bidding|investing|subscribing|buying)\b",
]

DOMAIN_SYNONYMS: Dict[str, List[str]] = {
    "cash": ["operating", "ocf", "working", "capital", "inventories", "receivables", "cashflow"],
    "ocf": ["operating", "cash", "working", "capital", "inventories", "receivables"],
    "working": ["inventories", "receivables", "payables", "cycle", "days", "cash"],
    "litigation": ["proceedings", "tax", "criminal", "civil", "disputes", "pending", "claims"],
    "risk": ["concentration", "customers", "defence", "tender", "import", "delay", "margin"],
    "anchor": ["mutual", "insurer", "fpi", "lock", "allotment", "shares"],
    "peer": ["valuation", "multiple", "paras", "patterns", "astra", "zen", "bharat"],
    "order": ["backlog", "book", "contracts", "defence", "pipeline"],
    "drhp": ["revision", "reduced", "ofs", "shares", "order", "changed"],
    "revenue": ["sales", "top-line", "topline", "turnover", "export", "deferred", "decline", "contract", "drop", "west", "asia"],
    "top-line": ["revenue", "sales", "export", "deferred", "decline", "drop", "west", "asia", "conflict"],
    "topline": ["revenue", "sales", "export", "deferred", "decline", "drop", "west", "asia", "conflict"],
    "drop": ["decline", "declined", "decrease", "decreased", "contract", "contracted", "deferred", "reduction", "fell"],
    "contract": ["decline", "declined", "decrease", "drop", "deferred", "export", "west", "asia"],
    "export": ["international", "west", "asia", "geopolitical", "conflict", "deferred", "overseas"],
}

SECTION_PATTERNS: List[Tuple[str, str]] = [
    ("RISK_FACTORS", r"\brisk\s+factors?\b|internal\s+risks|external\s+risks"),
    ("MDA", r"management.?s\s+discussion\s+and\s+analysis|results\s+of\s+operations|revenue\s+from\s+operations"),
    ("LITIGATION", r"outstanding\s+litigation|material\s+developments|legal\s+proceedings|tax\s+proceedings"),
    ("RELATED_PARTY", r"related\s+party\s+transactions?"),
    ("BASIS_FOR_OFFER_PRICE", r"basis\s+for\s+offer\s+price|listed\s+industry\s+peers|accounting\s+ratios"),
    ("OUR_BUSINESS", r"\bour\s+business\b|manufacturing\s+facilit|competitive\s+strengths"),
    ("FINANCIAL_STATEMENTS", r"restated\s+consolidated\s+statement|cash\s+flows?\s+from\s+operating"),
]


def _detect_section_tag(text: str) -> str:
    head = (text or "")[:1200].lower()
    for tag, pat in SECTION_PATTERNS:
        if re.search(pat, head):
            return tag
    return "GENERAL"


def _chunk_page_text(
    doc_id: str,
    pdf_page: int,
    printed_page: str,
    page_text: str,
    chunk_chars: int = 1100,
    overlap: int = 200,
) -> List[Dict[str, Any]]:
    sec = _detect_section_tag(page_text)
    if len(page_text) <= chunk_chars:
        return [{
            "doc_id": doc_id,
            "pdf_page": pdf_page,
            "printed_page": printed_page,
            "section_tag": sec,
            "page_text": page_text,
        }]
    chunks: List[Dict[str, Any]] = []
    start = 0
    while start < len(page_text):
        end = min(len(page_text), start + chunk_chars)
        sub = page_text[start:end].strip()
        if len(sub) >= 60:
            chunks.append({
                "doc_id": doc_id,
                "pdf_page": pdf_page,
                "printed_page": printed_page,
                "section_tag": sec,
                "page_text": sub,
            })
        if end >= len(page_text):
            break
        start = max(start + 1, end - overlap)
    return chunks


def _char_ngram_vec(text: str, n: int = 3) -> Counter:
    cleaned = re.sub(r"[^a-z0-9\s]", " ", (text or "").lower())
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    grams: List[str] = []
    for tok in _tokenize(cleaned):
        grams.append(f"w:{tok}")
        if len(tok) >= n:
            grams.extend(tok[i : i + n] for i in range(len(tok) - n + 1))
    return Counter(grams)


def _cosine_counter(a: Counter, b: Counter) -> float:
    if not a or not b:
        return 0.0
    common = set(a.keys()) & set(b.keys())
    if not common:
        return 0.0
    dot = sum(a[k] * b[k] for k in common)
    na = math.sqrt(sum(v * v for v in a.values()))
    nb = math.sqrt(sum(v * v for v in b.values()))
    if na <= 0 or nb <= 0:
        return 0.0
    return dot / (na * nb)


def _is_recommendation_query(question: str) -> bool:
    low = question.strip().lower()
    return any(re.search(pat, low) for pat in RECOMMENDATION_PATTERNS)


def _tokenize(text: str) -> List[str]:
    return [t for t in re.findall(r"[a-z0-9]{2,}", text.lower()) if t not in STOPWORDS]


def _ensure_doc_pages_cached(conn: sqlite3.Connection, doc_row: Dict[str, Any]) -> int:
    doc_id = doc_row["doc_id"]
    cnt = conn.execute("SELECT COUNT(*) FROM document_pages_cache WHERE doc_id=?", (doc_id,)).fetchone()[0]
    if cnt > 0:
        return int(cnt)

    pdf_path = Path(doc_row["storage_uri"])
    if not pdf_path.exists() or pdf_path.suffix.lower() != ".pdf":
        return 0

    pdf = pymupdf.open(pdf_path)
    batch: List[Tuple[str, int, Optional[str], str]] = []
    for idx in range(len(pdf)):
        raw = pdf[idx].get_text("text") or ""
        # Detect printed page number near top/bottom line
        lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
        printed: Optional[str] = None
        for probe in (lines[:2] + lines[-2:]):
            if re.fullmatch(r"\d{1,4}", probe):
                printed = probe
                break
        cleaned = _clean_page_text(raw)
        if len(cleaned) >= 40:
            batch.append((doc_id, idx + 1, printed or str(idx + 1), cleaned[:6000]))
    pdf.close()

    if batch:
        conn.executemany(
            "INSERT OR REPLACE INTO document_pages_cache (doc_id, pdf_page, printed_page, page_text) VALUES (?, ?, ?, ?)",
            batch,
        )
        conn.commit()
    return len(batch)


def _find_snippet_bbox(pdf_path: Path, pdf_page: int, snippet: str) -> Optional[Dict[str, float]]:
    """Finds a clean PyMuPDF highlight rectangle on the cited page for the best phrase in snippet."""
    if not pdf_path.exists() or not snippet:
        return None
    try:
        doc = pymupdf.open(pdf_path)
        if pdf_page < 1 or pdf_page > len(doc):
            doc.close()
            return None
        page = doc[pdf_page - 1]
        words = [w for w in re.findall(r"[A-Za-z0-9₹.,%/-]+", snippet) if len(w) >= 2]
        # Try 5-word, then 4-word, then 3-word windows to anchor a reliable line bbox
        for win in (5, 4, 3):
            for start in range(0, min(len(words) - win + 1, 14), 2):
                phrase = " ".join(words[start : start + win])
                hits = page.search_for(phrase)
                if hits:
                    r = hits[0]
                    bbox = {
                        "x0": round(max(0.0, r.x0 - 4), 2),
                        "y0": round(max(0.0, r.y0 - 3), 2),
                        "x1": round(min(page.rect.width, r.x1 + 4), 2),
                        "y1": round(min(page.rect.height, r.y1 + 3), 2),
                        "pageWidth": round(page.rect.width, 2),
                        "pageHeight": round(page.rect.height, 2),
                    }
                    doc.close()
                    return bbox
        doc.close()
    except Exception:
        return None
    return None


import os
import math

EMBED_MODEL = os.getenv("AU_EMBED_MODEL", "nomic-embed-text")
OLLAMA_HOST = os.getenv("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/")


def _ollama_embed(texts: List[str], timeout: float = 8.0) -> Optional[List[List[float]]]:
    """Calls local Ollama /api/embed; returns None cleanly if Ollama is offline."""
    if not texts:
        return []
    try:
        payload = json.dumps({"model": EMBED_MODEL, "input": texts}).encode("utf-8")
        req = urllib.request.Request(
            f"{OLLAMA_HOST}/api/embed",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            embs = data.get("embeddings")
            if isinstance(embs, list) and len(embs) == len(texts):
                return embs
    except Exception:
        return None
    return None


def _dense_cosine(a: List[float], b: List[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return (dot / (na * nb)) if (na > 0 and nb > 0) else 0.0


def _fuse_dense_embeddings_rrf(
    conn: sqlite3.Connection,
    deal_id: str,
    query: str,
    chunks: List[Dict[str, Any]],
    bm25_ranked: List[Any],
) -> Tuple[Optional[List[Tuple[int, float]]], str]:
    """
    Embeds top BM25/section candidates (cached in SQLite chunk_embeddings) + query via local Ollama.
    Returns (dense_ranked, 'HYBRID_BM25_DENSE_EMBEDDINGS') on success,
    or (None, 'HYBRID_BM25_CHAR_FALLBACK') if Ollama is unreachable.
    """
    cand_indices = [idx for idx, _sc, _, _ in bm25_ranked[:40]]
    if not cand_indices:
        return None, "HYBRID_BM25_CHAR_FALLBACK"

    # Load cached vectors
    cached: Dict[str, List[float]] = {}
    try:
        for r in conn.execute(
            "SELECT chunk_key, vector_json FROM chunk_embeddings WHERE deal_id=? AND model_name=?",
            (deal_id, EMBED_MODEL),
        ).fetchall():
            cached[r["chunk_key"]] = json.loads(r["vector_json"])
    except Exception:
        cached = {}

    missing_keys: List[str] = []
    missing_texts: List[str] = []
    idx_to_key: Dict[int, str] = {}
    for ci in cand_indices:
        ch = chunks[ci]
        ckey = f"{ch['doc_id']}:p{ch['pdf_page']}:{hash(ch['page_text'][:200])}"
        idx_to_key[ci] = ckey
        if ckey not in cached:
            missing_keys.append(ckey)
            missing_texts.append((ch["page_text"] or "")[:1200])

    # Embed query + any missing chunks
    q_embs = _ollama_embed([query], timeout=6.0)
    if not q_embs:
        return None, "HYBRID_BM25_CHAR_FALLBACK"
    q_vec = q_embs[0]

    if missing_texts:
        new_embs = _ollama_embed(missing_texts, timeout=15.0)
        if not new_embs:
            return None, "HYBRID_BM25_CHAR_FALLBACK"
        for ck, vec in zip(missing_keys, new_embs):
            cached[ck] = vec
            try:
                conn.execute(
                    "INSERT OR REPLACE INTO chunk_embeddings (deal_id, chunk_key, model_name, vector_json) VALUES (?, ?, ?, ?)",
                    (deal_id, ck, EMBED_MODEL, json.dumps(vec)),
                )
            except Exception:
                pass
        try:
            conn.commit()
        except Exception:
            pass

    dense_scored = [
        (ci, _dense_cosine(q_vec, cached[idx_to_key[ci]]))
        for ci in cand_indices
        if idx_to_key[ci] in cached
    ]
    dense_scored.sort(key=lambda x: x[1], reverse=True)
    return dense_scored, "HYBRID_BM25_DENSE_EMBEDDINGS"


from backend.claim_verifier import build_evidence_index_for_deal, verify_text_claims


def _call_ollama_copilot(question: str, evidence_block: str) -> Tuple[Optional[str], str]:
    prompt = (
        "You are AU Nirnay, an institutional IPO diligence copilot for AU Small Finance Bank.\n"
        "STRICT RULES:\n"
        "1. Answer the banker's question in 3 concise, factual sentences using ONLY the VERIFIED EVIDENCE below.\n"
        "2. Cite printed page numbers inline like [RHP p.336] whenever referencing an excerpt.\n"
        "3. Copy all numbers, percentages, and INR values verbatim — NEVER invent or extrapolate digits.\n"
        "4. NEVER give a Bid / Do Not Bid / Invest / Avoid recommendation.\n\n"
        f"VERIFIED EVIDENCE:\n{evidence_block[:5500]}\n\n"
        f"BANKER QUESTION: {question}\n\n"
        "FACTUAL ANSWER:"
    )
    body = json.dumps({
        "model": OLLAMA_MODEL,
        "prompt": prompt,
        "stream": False,
        "options": {"temperature": 0.0, "num_predict": 240},
    }).encode("utf-8")

    req = urllib.request.Request(OLLAMA_URL, data=body, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=35) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            txt = (data.get("response") or "").strip()
            if txt:
                return txt, "OLLAMA_QWEN2.5_7B"
    except (urllib.error.URLError, TimeoutError, Exception):
        return None, "VERIFIED_EXTRACTIVE_COPILOT"
    return None, "VERIFIED_EXTRACTIVE_COPILOT"


def answer_rhp_question(
    conn: sqlite3.Connection,
    deal_id: str,
    question: str,
    use_llm: bool = True,
    exclude_restricted: bool = False,
) -> Dict[str, Any]:
    t0 = time.perf_counter()
    q_clean = question.strip()
    if len(q_clean) < 3:
        raise ValueError("Question must be at least 3 characters.")

    deal = dict(conn.execute("SELECT * FROM deal_state WHERE deal_id=?", (deal_id,)).fetchone())
    ver = deal["current_version"]

    # Load verified SQLite metrics & filing deltas for grounded context
    metrics_rows = [
        dict(r)
        for r in conn.execute(
            "SELECT metric_code, metric_name, display_value, exception_status FROM calculated_metrics WHERE deal_id=? AND version=?",
            (deal_id, ver),
        ).fetchall()
    ]
    m_map = {m["metric_code"]: m for m in metrics_rows}
    open_ex = conn.execute(
        "SELECT COUNT(*) FROM exceptions WHERE deal_id=? AND version=? AND adjudication_status='OPEN'",
        (deal_id, ver),
    ).fetchone()[0]

    # 1. Zero Auto-Decisions Governance Guard
    if _is_recommendation_query(q_clean):
        pe_s = m_map.get("M-09", {}).get("display_value", "N/A")
        ocf_s = m_map.get("M-21", {}).get("display_value", "N/A")
        wc_s = m_map.get("M-19", {}).get("display_value", "N/A")
        ans = (
            f"GOVERNANCE GUARD (Zero Auto-Decisions): AU Nirnay is strictly prohibited from issuing Bid / Do Not Bid / Subscribe recommendations. "
            f"For committee deliberation on {deal['issuer_name']}, key verified facts are: Policy Gate = {deal['overall_policy_status']} "
            f"({open_ex} open exception(s)), Cap P/E = {pe_s}, Cash Conversion (OCF/PAT) = {ocf_s}, and Net Working Capital = {wc_s}. "
            f"Final decision fields remain strictly blank in Section 10 of the IC Note for AU Bankers."
        )
        return {
            "deal_id": deal_id,
            "version": ver,
            "question": q_clean,
            "answer": ans,
            "engine_used": "GOVERNANCE_GUARD",
            "claim_verifier_passed": True,
            "unbound_stripped": [],
            "governance_blocked": True,
            "citations": [],
            "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
        }

    # 2. Retrieve primary RHP / DRHP documents (respecting confidentiality & Sandbox guards)
    docs = [
        dict(r)
        for r in conn.execute(
            """
            SELECT * FROM documents
            WHERE deal_id = ? AND detected_type IN ('RHP', 'DRHP', 'ANCHOR_LETTER') AND primary_evidence_allowed = 1
            ORDER BY CASE detected_type WHEN 'RHP' THEN 1 WHEN 'ANCHOR_LETTER' THEN 2 ELSE 3 END, doc_id
            """,
            (deal_id,),
        ).fetchall()
    ]
    if exclude_restricted:
        docs = [
            d for d in docs
            if str(d.get("confidentiality") or "").upper() != "RESTRICTED"
            and "RESTRICTED" not in str(d.get("license_flag") or "").upper()
        ]

    # Focus page search on RHP (or DRHP if no RHP yet)
    primary_docs = [d for d in docs if d["detected_type"] == "RHP"] or [d for d in docs if d["detected_type"] == "DRHP"] or docs[:1]
    for drow in primary_docs:
        _ensure_doc_pages_cached(conn, drow)

    # 3. Section-Aware Chunking + Hybrid BM25 Lexical & Local Semantic Cosine + RRF Reranking
    q_tokens = _tokenize(q_clean)
    expanded: Set[str] = set(q_tokens)
    for tok in q_tokens:
        if tok in DOMAIN_SYNONYMS:
            expanded.update(DOMAIN_SYNONYMS[tok])

    q_vec = _char_ngram_vec(q_clean + " " + " ".join(sorted(expanded - set(q_tokens))))

    # Detect query section intent for gentle section-aware boost
    q_low_for_sec = q_clean.lower()
    target_secs: Set[str] = set()
    if any(k in q_low_for_sec for k in ("risk", "conflict", "west asia", "export", "concentrat", "delay")):
        target_secs.add("RISK_FACTORS")
    if any(k in q_low_for_sec for k in ("revenue", "top-line", "topline", "drop", "declin", "contract", "margin", "mda", "ebitda", "ocf", "cash")):
        target_secs.update({"MDA", "RISK_FACTORS"})
    if any(k in q_low_for_sec for k in ("litigation", "suit", "court", "tax", "gst")):
        target_secs.add("LITIGATION")
    if any(k in q_low_for_sec for k in ("peer", "valuation", "p/e", "price")):
        target_secs.add("BASIS_FOR_OFFER_PRICE")

    doc_ids = [d["doc_id"] for d in primary_docs]
    doc_by_id = {d["doc_id"]: d for d in primary_docs}
    chunks: List[Dict[str, Any]] = []

    if doc_ids:
        placeholders = ",".join("?" for _ in doc_ids)
        all_pages = conn.execute(
            f"SELECT doc_id, pdf_page, printed_page, page_text FROM document_pages_cache WHERE doc_id IN ({placeholders})",
            doc_ids,
        ).fetchall()

        for pg in all_pages:
            txt = pg["page_text"]
            low = txt.lower()
            if "table of contents" in low[:250] or pg["pdf_page"] <= 5:
                continue
            chunks.extend(
                _chunk_page_text(
                    pg["doc_id"],
                    int(pg["pdf_page"]),
                    pg["printed_page"] or str(pg["pdf_page"]),
                    txt,
                )
            )

    bm25_scores: List[Tuple[int, float, int, int]] = []
    sem_scores: List[Tuple[int, float]] = []
    if chunks and (q_tokens or expanded):
        n_docs = len(chunks)
        doc_freqs: Counter = Counter()
        chunk_toks: List[List[str]] = []
        for ch in chunks:
            toks = _tokenize(ch["page_text"])
            chunk_toks.append(toks)
            for t in set(toks):
                doc_freqs[t] += 1
        avg_dl = sum(len(t) for t in chunk_toks) / max(1, n_docs)
        k1, b = 1.5, 0.75

        for idx, ch in enumerate(chunks):
            toks = chunk_toks[idx]
            tf = Counter(toks)
            dl = len(toks)
            bm25 = 0.0
            exact_hits = 0
            syn_hits = 0
            for qt in q_tokens:
                f = tf.get(qt, 0)
                if f > 0:
                    exact_hits += 1
                    idf = math.log(1.0 + (n_docs - doc_freqs[qt] + 0.5) / (doc_freqs[qt] + 0.5))
                    bm25 += idf * ((f * (k1 + 1.0)) / (f + k1 * (1.0 - b + b * (dl / max(1.0, avg_dl)))))
            for syn in (expanded - set(q_tokens)):
                f = tf.get(syn, 0)
                if f > 0:
                    syn_hits += 1
                    idf = math.log(1.0 + (n_docs - doc_freqs[syn] + 0.5) / (doc_freqs[syn] + 0.5))
                    bm25 += 0.65 * idf * ((f * (k1 + 1.0)) / (f + k1 * (1.0 - b + b * (dl / max(1.0, avg_dl)))))
            if ch["section_tag"] in target_secs and (exact_hits > 0 or syn_hits > 0 or bm25 > 0):
                bm25 *= 1.15
            sem = _cosine_counter(q_vec, _char_ngram_vec(ch["page_text"]))
            bm25_scores.append((idx, bm25, exact_hits, syn_hits))
            sem_scores.append((idx, sem))

    # Reciprocal Rank Fusion (RRF) — run dense embeddings BEFORE abstention so true semantic matches aren't dropped
    bm25_ranked = sorted(bm25_scores, key=lambda x: x[1], reverse=True)
    sem_ranked = sorted(sem_scores, key=lambda x: x[1], reverse=True)
    dense_ranked, retrieval_mode = _fuse_dense_embeddings_rrf(conn, deal_id, q_clean, chunks, bm25_ranked)
    active_sem_ranked = dense_ranked if dense_ranked is not None else sem_ranked

    top_bm25 = bm25_ranked[0][1] if bm25_ranked else 0.0
    top_exact = max((x[2] for x in bm25_ranked[:5]), default=0)
    top_syn = max((x[3] for x in bm25_ranked[:5]), default=0)
    top_sem = active_sem_ranked[0][1] if active_sem_ranked else 0.0

    # Explicit Abstention Gate: require sufficient lexical+semantic grounding across the query
    top_distinct = max((x[2] + x[3] for x in bm25_ranked[:5]), default=0)
    min_distinct_req = 2 if len(q_tokens) >= 3 else 1
    exact_cov = top_exact / max(1, len(q_tokens))
    missing_oov_entity = bool(chunks) and any(
        len(qt) >= 5 and qt not in DOMAIN_SYNONYMS and doc_freqs.get(qt, 0) == 0
        for qt in q_tokens
    )
    if (
        not chunks
        or (top_bm25 < 0.5 and top_sem < 0.18)
        or (top_exact == 0 and top_syn == 0 and top_sem < 0.25)
        or (top_distinct < min_distinct_req and top_bm25 < 2.8 and top_sem < 0.22)
        or (len(q_tokens) >= 4 and exact_cov < 0.45 and top_syn < 2 and top_sem < 0.25)
        or (missing_oov_entity and top_syn < 2 and top_sem < 0.45)
    ):
        return {
            "deal_id": deal_id,
            "version": ver,
            "question": q_clean,
            "retrieval_mode": retrieval_mode,
            "answer": "Insufficient grounded evidence in ingested filings to answer this question.",
            "engine_used": "ABSTENTION_LOW_RELEVANCE",
            "claim_verifier_passed": True,
            "unbound_stripped": [],
            "governance_blocked": False,
            "abstained": True,
            "citations": [],
            "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
        }

    rrf_map: Dict[int, float] = {}
    for rank, (idx, sc, _, _) in enumerate(bm25_ranked[:40], start=1):
        if sc > 0:
            rrf_map[idx] = rrf_map.get(idx, 0.0) + 1.0 / (60.0 + rank)
    for rank, (idx, sc) in enumerate(active_sem_ranked[:40], start=1):
        if sc > 0.05:
            rrf_map[idx] = rrf_map.get(idx, 0.0) + (1.0 if dense_ranked is not None else 0.85) / (60.0 + rank)

    fused_ids = [idx for idx, _ in sorted(rrf_map.items(), key=lambda x: x[1], reverse=True)]
    seen_pages: Set[Tuple[str, int]] = set()
    top_pages: List[Dict[str, Any]] = []
    for idx in fused_ids:
        ch = chunks[idx]
        pk = (ch["doc_id"], int(ch["pdf_page"]))
        if pk in seen_pages:
            continue
        seen_pages.add(pk)
        top_pages.append(ch)
        if len(top_pages) >= 4:
            break

    # 4. Extract best non-boilerplate snippet + real PyMuPDF bbox per cited page
    citations: List[Dict[str, Any]] = []
    evidence_blobs: List[str] = []

    for pg in top_pages:
        drow = doc_by_id[pg["doc_id"]]
        sents = [s.strip() for s in re.split(r"(?<=[.!?])\s+", pg["page_text"]) if s.strip()]
        best_sent = ""
        best_sc = -1.0
        for s in sents:
            if _is_boilerplate(s):
                continue
            s_low = s.lower()
            sc = sum(3.0 for qt in q_tokens if qt in s_low) + sum(1.0 for sy in expanded if sy in s_low)
            if re.search(r"\d", s):
                sc += 1.5
            if sc > best_sc:
                best_sc = sc
                best_sent = s
        if not best_sent and sents:
            best_sent = sents[0][:240]

        bbox = _find_snippet_bbox(Path(drow["storage_uri"]), int(pg["pdf_page"]), best_sent)
        citations.append(
            {
                "doc_id": drow["doc_id"],
                "file_name": drow["file_name"],
                "detected_type": drow["detected_type"],
                "printed_page": pg["printed_page"] or str(pg["pdf_page"]),
                "pdf_page": int(pg["pdf_page"]),
                "snippet": best_sent[:260],
                "bbox": bbox,
            }
        )
        evidence_blobs.append(f"[{drow['detected_type']} p.{pg['printed_page']}] {pg['page_text'][:1400]}")

    # 5. Build Structured SQLite Context (Verified Metrics + DRHP->RHP Filing Drift)
    structured_lines: List[str] = []
    q_low = q_clean.lower()

    if any(k in q_low for k in ("drhp", "change", "changed", "drift", "diff", "revision", "cut", "shrink")):
        deltas = compute_filing_deltas(conn, deal_id)
        for dl in deltas:
            structured_lines.append(
                f"Filing Drift ({dl['label']}): {dl['drhp_display']} ({dl['drhp_citation']}) -> {dl['rhp_display']} ({dl['rhp_citation']})"
                + (f" ({dl['pct_change']:+.2f}%)." if dl.get("pct_change") is not None else ".")
            )

    relevant_metric_codes = []
    if any(k in q_low for k in ("cash", "ocf", "working", "inventory", "receivable", "conversion")):
        relevant_metric_codes += ["M-21", "M-19", "M-04", "M-06"]
    if any(k in q_low for k in ("valuation", "p/e", "pe", "peer", "price", "mcap", "multiple", "ev")):
        relevant_metric_codes += ["M-01", "M-09", "M-10", "M-12", "M-13"]
    if any(k in q_low for k in ("margin", "revenue", "growth", "profit", "ebitda", "roce", "roe")):
        relevant_metric_codes += ["M-03", "M-05", "M-06", "M-17", "M-18", "M-20"]
    if any(k in q_low for k in ("anchor", "float", "ofs", "issue", "offer", "order")):
        relevant_metric_codes += ["M-02", "M-14", "M-15", "M-16"]
    if not relevant_metric_codes:
        relevant_metric_codes = ["M-01", "M-02", "M-03", "M-09", "M-21"]

    for code in dict.fromkeys(relevant_metric_codes):
        if code in m_map:
            m = m_map[code]
            structured_lines.append(f"{m['metric_name']}: {m['display_value']} ({m['exception_status']}).")

    if structured_lines:
        evidence_blobs.insert(0, "VERIFIED SQLITE METRICS & DELTAS:\n" + "\n".join(structured_lines))

    # 6. Synthesize via Ollama Qwen2.5-7B or Deterministic Verified Extractive Fallback
    raw_ans: Optional[str] = None
    engine_used = "VERIFIED_EXTRACTIVE_COPILOT"
    if use_llm:
        raw_ans, engine_used = _call_ollama_copilot(q_clean, "\n\n".join(evidence_blobs))

    if not raw_ans:
        engine_used = "VERIFIED_EXTRACTIVE_COPILOT"
        parts: List[str] = []
        if structured_lines:
            parts.append("Verified Deal Figures: " + " ".join(structured_lines[:3]))
        for cit in citations[:2]:
            if cit["snippet"]:
                parts.append(f"[{cit['detected_type']} p.{cit['printed_page']}] {cit['snippet']}")
        raw_ans = " ".join(parts) if parts else "No matching passages found in the ingested filing for this query."

    ev_index, ev_flags = build_evidence_index_for_deal(conn, deal_id, version=ver)
    # Also allow verified citation excerpt numbers when no entity-bound conflict exists
    cv_res = verify_text_claims(raw_ans, ev_index, ev_flags)
    verified_ans = cv_res["verified_text"]
    stripped = [f"[{v.get('code')}] {v.get('sentence')}" for v in cv_res["violations"]]
    verifier_ok = bool(cv_res["passed"])
    if not verified_ans:
        verified_ans = "The cited RHP excerpts and verified financial metrics above provide the primary factual record; no additional numeric claims could be verified without ambiguity."

    return {
        "deal_id": deal_id,
        "version": ver,
        "question": q_clean,
        "answer": verified_ans,
        "engine_used": engine_used,
        "retrieval_mode": retrieval_mode,
        "claim_verifier_passed": verifier_ok,
        "unbound_stripped": stripped,
        "governance_blocked": False,
        "abstained": False,
        "citations": citations,
        "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
    }

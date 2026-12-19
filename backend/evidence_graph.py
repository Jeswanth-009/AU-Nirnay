from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import backend.db as db_mod

LIFECYCLE_STAGES = [
    ("DRHP", "DRHP Filed"),
    ("RHP", "RHP Filed"),
    ("PRICE_BAND", "Price Band Live"),
    ("ANCHOR", "Anchor Closed"),
    ("SUBSCRIPTION_LIVE", "Day 1–3 Subscription"),
    ("IC_DECISION", "IC Review & Sign-Off"),
    ("POST_LISTING_SL", "Post-Listing 5% SL Monitor"),
]
VALID_STAGE_CODES = {code for code, _ in LIFECYCLE_STAGES}


def init_phase4_tables(existing_conn: Optional[Any] = None) -> None:
    conn = existing_conn or db_mod.get_conn()
    owns_conn = existing_conn is None
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS selling_shareholders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            deal_id TEXT NOT NULL,
            shareholder_name TEXT NOT NULL,
            category TEXT NOT NULL,
            shares_offered INTEGER,
            waca_inr TEXT,
            waca_display TEXT,
            exit_multiple_display TEXT,
            exit_multiple_numeric TEXT,
            pdf_page INTEGER,
            source_file TEXT,
            created_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS board_directors (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            deal_id TEXT NOT NULL,
            director_name TEXT NOT NULL,
            designation TEXT NOT NULL,
            category TEXT NOT NULL,
            din TEXT,
            pdf_page INTEGER,
            source_file TEXT,
            created_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS evidence_links (
            link_id INTEGER PRIMARY KEY AUTOINCREMENT,
            deal_id TEXT NOT NULL,
            version TEXT NOT NULL,
            src_type TEXT NOT NULL,   -- DOCUMENT | EXTRACTED_FIELD | CALCULATED_METRIC | POLICY_RULE | IC_SECTION
            src_id TEXT NOT NULL,
            dst_type TEXT NOT NULL,   -- EXTRACTED_FIELD | CALCULATED_METRIC | POLICY_RULE | IC_SECTION | APPROVAL_EVENT
            dst_id TEXT NOT NULL,
            relation TEXT NOT NULL,   -- EXTRACTED_FROM | INPUT_TO | EVALUATED_BY | CITED_IN | APPROVED_BY
            meta_json TEXT,
            created_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_ev_links_deal ON evidence_links(deal_id, version, src_id, dst_id)"
    )

    # Idempotently add lifecycle_stage column to deal_state
    cols = {r[1] for r in conn.execute("PRAGMA table_info(deal_state)").fetchall()}
    if "lifecycle_stage" not in cols:
        conn.execute("ALTER TABLE deal_state ADD COLUMN lifecycle_stage TEXT DEFAULT 'RHP'")
    conn.commit()
    if owns_conn:
        conn.close()


def infer_lifecycle_stage(deal_id: str) -> str:
    """Infers current IPO lifecycle stage from ingested filings, public snapshots, and approvals."""
    init_phase4_tables()
    conn = db_mod.get_conn()
    deal = conn.execute("SELECT lifecycle_stage FROM deal_state WHERE deal_id=?", (deal_id,)).fetchone()
    if deal and deal["lifecycle_stage"] in ("IC_DECISION", "POST_LISTING_SL"):
        conn.close()
        return deal["lifecycle_stage"]

    doc_types = {
        str(r["detected_type"] or "").upper()
        for r in conn.execute("SELECT detected_type FROM documents WHERE deal_id=?", (deal_id,)).fetchall()
    }
    approved = conn.execute(
        "SELECT COUNT(*) FROM ic_note_sections WHERE deal_id=? AND reviewer_status='APPROVED'",
        (deal_id,),
    ).fetchone()[0]
    conn.close()

    if approved >= 5:
        stage = "IC_DECISION"
    elif "PUBLIC_SNAPSHOT" in doc_types:
        stage = "SUBSCRIPTION_LIVE"
    elif "ANCHOR_LETTER" in doc_types:
        stage = "ANCHOR"
    elif "PRICE_BAND_AD" in doc_types or "NSE_POSTANCHOR_PARAMS" in doc_types:
        stage = "PRICE_BAND"
    elif "RHP" in doc_types:
        stage = "RHP"
    else:
        stage = "DRHP"

    conn = db_mod.get_conn()
    conn.execute("UPDATE deal_state SET lifecycle_stage=? WHERE deal_id=?", (stage, deal_id))
    conn.commit()
    conn.close()
    return stage


def update_lifecycle_stage(deal_id: str, stage: str) -> str:
    st = stage.strip().upper()
    if st not in VALID_STAGE_CODES:
        raise ValueError(f"Invalid lifecycle stage '{stage}'. Valid: {sorted(VALID_STAGE_CODES)}")
    init_phase4_tables()
    conn = db_mod.get_conn()
    conn.execute("UPDATE deal_state SET lifecycle_stage=? WHERE deal_id=?", (st, deal_id))
    conn.commit()
    conn.close()
    return st


def rebuild_deal_evidence_graph(deal_id: str, version: str) -> Dict[str, Any]:
    """
    Populates the 6-hop relational Evidence Graph for (deal_id, version):
      1. DOCUMENT -> EXTRACTED_FIELD (page + bbox coordinates)
      2. EXTRACTED_FIELD -> CALCULATED_METRIC (formula lineage)
      3. CALCULATED_METRIC -> POLICY_RULE (policy evaluation)
      4. CALCULATED_METRIC & POLICY_RULE -> IC_SECTION (IC Note claims)
      5. IC_SECTION -> APPROVAL_EVENT (human Maker/Checker sign-off)
    """
    init_phase4_tables()
    now = datetime.now(timezone.utc).isoformat()
    conn = db_mod.get_conn()
    conn.execute("DELETE FROM evidence_links WHERE deal_id=? AND version=?", (deal_id, version))

    links: List[tuple] = []

    def _add(st: str, sid: str, dt: str, did: str, rel: str, meta: Optional[dict] = None) -> None:
        links.append((deal_id, version, st, sid, dt, did, rel, json.dumps(meta or {}), now))

    # Hop 1: DOCUMENT -> EXTRACTED_FIELD
    fields = conn.execute(
        "SELECT field_id, field_name, source_doc_id, printed_page, pdf_page, bbox_json, raw_value, period, basis "
        "FROM extracted_fields WHERE deal_id=?",
        (deal_id,),
    ).fetchall()
    field_by_name: Dict[str, List[dict]] = {}
    for f in fields:
        fd = dict(f)
        field_by_name.setdefault(str(fd["field_name"]).upper(), []).append(fd)
        if fd.get("source_doc_id"):
            _add(
                "DOCUMENT",
                str(fd["source_doc_id"]),
                "EXTRACTED_FIELD",
                str(fd["field_id"]),
                "EXTRACTED_FROM",
                {
                    "field_name": fd["field_name"],
                    "printed_page": fd["printed_page"],
                    "pdf_page": fd["pdf_page"],
                    "has_bbox": bool(fd.get("bbox_json")),
                },
            )

    # Hop 2: EXTRACTED_FIELD -> CALCULATED_METRIC
    metrics = conn.execute(
        "SELECT metric_code, metric_name, display_value, formula_excel, lineage_note "
        "FROM calculated_metrics WHERE deal_id=? AND version=?",
        (deal_id, version),
    ).fetchall()
    metric_to_fields = {
        "M-01": ["POST_ISSUE_SHARES", "CAP_PRICE"],
        "M-02": ["OFS_SHARES", "FRESH_ISSUE_SHARES", "CAP_PRICE"],
        "M-03": ["REVENUE_FROM_OPS"],
        "M-04": ["REVENUE_FROM_OPS"],
        "M-05": ["RESTATED_PBT", "OTHER_INCOME", "FINANCE_COSTS", "DEPRECIATION"],
        "M-06": ["RESTATED_PAT"],
        "M-08": ["TOTAL_EQUITY"],
        "M-09": ["CAP_PRICE", "DILUTED_EPS"],
        "M-17": ["COST_OF_MATERIALS", "CHANGES_IN_INVENTORIES", "REVENUE_FROM_OPS"],
        "M-18": ["INVENTORIES", "TRADE_RECEIVABLES", "TRADE_PAYABLES"],
        "M-19": ["INVENTORIES", "TRADE_RECEIVABLES", "TRADE_PAYABLES", "REVENUE_FROM_OPS"],
        "M-20": ["SHORT_TERM_BORROWINGS", "LONG_TERM_BORROWINGS", "TOTAL_EQUITY"],
        "M-21": ["NET_OCF", "RESTATED_PAT"],
    }
    metric_codes = set()
    for m in metrics:
        mc = str(m["metric_code"])
        metric_codes.add(mc)
        seen_fids: set[str] = set()
        for fname in metric_to_fields.get(mc, []):
            for fd in field_by_name.get(fname, []):
                fid = str(fd["field_id"])
                if fid not in seen_fids:
                    seen_fids.add(fid)
                    _add(
                        "EXTRACTED_FIELD",
                        fid,
                        "CALCULATED_METRIC",
                        mc,
                        "INPUT_TO",
                        {"metric_name": m["metric_name"], "display_value": m["display_value"]},
                    )

    # Hop 3: CALCULATED_METRIC -> POLICY_RULE (deterministic canonical mapping)
    metric_to_policy = {
        "M-01": ["POL-02", "POL-06", "LIM-01"],
        "M-02": ["POL-04", "LIM-03", "LIM-04"],
        "M-06": ["POL-03"],
        "M-09": ["POL-07"],
        "M-19": ["POL-09"],
        "M-21": ["POL-09"],
    }
    for mc, prules in metric_to_policy.items():
        if mc in metric_codes:
            for pr in prules:
                _add("CALCULATED_METRIC", mc, "POLICY_RULE", pr, "EVALUATED_BY", {"metric_code": mc})

    # Hop 4: CALCULATED_METRIC / POLICY_RULE -> IC_SECTION
    metric_to_sec = {
        "M-01": "SEC-1", "M-02": "SEC-3", "M-03": "SEC-4", "M-04": "SEC-4",
        "M-05": "SEC-4", "M-06": "SEC-4", "M-08": "SEC-4", "M-09": "SEC-7",
        "M-17": "SEC-4", "M-18": "SEC-4", "M-19": "SEC-6", "M-20": "SEC-4",
        "M-21": "SEC-6", "M-22": "SEC-4", "M-23": "SEC-4", "M-24": "SEC-4", "M-25": "SEC-4",
    }
    for mc, sec_id in metric_to_sec.items():
        if mc in metric_codes:
            _add("CALCULATED_METRIC", mc, "IC_SECTION", sec_id, "CITED_IN", {"section": sec_id})
    for pr in ("POL-01", "POL-02", "POL-03", "POL-04", "POL-06", "POL-07", "POL-09", "LIM-01", "LIM-03", "LIM-04"):
        _add("POLICY_RULE", pr, "IC_SECTION", "SEC-9", "CITED_IN", {"section": "SEC-9"})

    # Hop 5: IC_SECTION -> APPROVAL_EVENT (from audit_events / ic_note_sections)
    approvals = conn.execute(
        "SELECT seq_no, actor_id, action, target_ref, timestamp_utc, event_hash "
        "FROM audit_events WHERE deal_id=? AND action IN ('REVIEW_IC_SECTION', 'CHECKER_APPROVE', 'POLICY_CONFIG_VERIFIED') "
        "ORDER BY seq_no DESC LIMIT 25",
        (deal_id,),
    ).fetchall()
    for ap in approvals:
        ev_id = f"AUDIT-{ap['seq_no']}"
        target_sec = "SEC-9"
        if ap["target_ref"] and "sec" in str(ap["target_ref"]).lower():
            m_sec = "".join(ch for ch in str(ap["target_ref"]) if ch.isdigit())
            if m_sec:
                target_sec = f"SEC-{m_sec}"
        _add(
            "IC_SECTION",
            target_sec,
            "APPROVAL_EVENT",
            ev_id,
            "APPROVED_BY",
            {
                "actor_id": ap["actor_id"],
                "action": ap["action"],
                "timestamp": ap["timestamp_utc"],
                "event_hash": str(ap["event_hash"])[:16],
            },
        )

    conn.executemany(
        """
        INSERT INTO evidence_links (
            deal_id, version, src_type, src_id, dst_type, dst_id, relation, meta_json, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        links,
    )
    conn.commit()
    conn.close()
    return {"deal_id": deal_id, "version": version, "total_links": len(links)}


def trace_evidence_node(deal_id: str, node_id: str, version: Optional[str] = None) -> Dict[str, Any]:
    """
    Traverses both upstream (to source PDF pages & bboxes) and downstream (to Policy Rules,
    IC Note sections & human Approval Events) from any node_id (e.g., 'SEC-4', 'POL-02', 'M-01', or a field_id).
    """
    init_phase4_tables()
    conn = db_mod.get_conn()
    if not version:
        row = conn.execute("SELECT current_version FROM deal_state WHERE deal_id=?", (deal_id,)).fetchone()
        version = row["current_version"] if row else "v1.0"

    all_links = [
        dict(r)
        for r in conn.execute(
            "SELECT src_type, src_id, dst_type, dst_id, relation, meta_json FROM evidence_links WHERE deal_id=? AND version=?",
            (deal_id, version),
        ).fetchall()
    ]
    conn.close()

    # BFS upstream (dst -> src) & downstream (src -> dst) up to 6 hops
    upstream_edges: List[Dict[str, Any]] = []
    downstream_edges: List[Dict[str, Any]] = []
    visited_up = {node_id}
    frontier_up = [node_id]
    for _ in range(6):
        nxt = []
        for cur in frontier_up:
            for e in all_links:
                if e["dst_id"] == cur:
                    edge_copy = {**e, "meta": json.loads(e["meta_json"] or "{}")}
                    edge_copy.pop("meta_json", None)
                    upstream_edges.append(edge_copy)
                    if e["src_id"] not in visited_up:
                        visited_up.add(e["src_id"])
                        nxt.append(e["src_id"])
        frontier_up = nxt
        if not frontier_up:
            break

    visited_dn = {node_id}
    frontier_dn = [node_id]
    for _ in range(6):
        nxt = []
        for cur in frontier_dn:
            for e in all_links:
                if e["src_id"] == cur:
                    edge_copy = {**e, "meta": json.loads(e["meta_json"] or "{}")}
                    edge_copy.pop("meta_json", None)
                    downstream_edges.append(edge_copy)
                    if e["dst_id"] not in visited_dn:
                        visited_dn.add(e["dst_id"])
                        nxt.append(e["dst_id"])
        frontier_dn = nxt
        if not frontier_dn:
            break

    hops_present = sorted({
        e["src_type"] for e in upstream_edges + downstream_edges
    } | {
        e["dst_type"] for e in upstream_edges + downstream_edges
    })

    return {
        "deal_id": deal_id,
        "version": version,
        "root_node_id": node_id,
        "hops_connected": hops_present,
        "upstream_lineage": upstream_edges,
        "downstream_impact": downstream_edges,
    }


def compute_blast_radius(
    conn: Any,
    deal_id: str,
    field_name: str,
    period: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Traverses evidence_links downstream (BFS) from a modified extracted field
    to identify every impacted metric, policy rule, IC Note section, and human approval.
    """
    from collections import deque

    init_phase4_tables(conn)
    fn = field_name.strip().upper()
    per = (period or "").strip().upper()

    rows = conn.execute(
        "SELECT src_type, src_id, dst_type, dst_id, relation FROM evidence_links WHERE deal_id=?",
        (deal_id,),
    ).fetchall()

    adj: Dict[str, List[Tuple[str, str]]] = {}
    seed_nodes: List[str] = []
    seen_seeds: set[str] = set()
    for r in rows:
        src_id, dst_id, dst_type = str(r["src_id"]), str(r["dst_id"]), str(r["dst_type"]).upper()
        adj.setdefault(src_id, []).append((dst_id, dst_type))
        su = src_id.upper()
        if fn in su and (not per or per in su or "AS_OF_OFFER" in su):
            if src_id not in seen_seeds:
                seen_seeds.add(src_id)
                seed_nodes.append(src_id)

    visited: set[str] = set(seed_nodes)
    q = deque(seed_nodes)
    affected_metrics: set[str] = set()
    affected_policies: set[str] = set()
    affected_ic_sections: set[str] = set()
    affected_approvals: set[str] = set()

    while q:
        cur = q.popleft()
        for nxt, ntype in adj.get(cur, []):
            if nxt in visited:
                continue
            visited.add(nxt)
            q.append(nxt)
            if "METRIC" in ntype:
                affected_metrics.add(nxt)
            elif "POLICY" in ntype:
                affected_policies.add(nxt)
            elif "IC_SECTION" in ntype or ntype == "IC":
                affected_ic_sections.add(nxt)
            elif "APPROVAL" in ntype or "AUDIT" in ntype:
                affected_approvals.add(nxt)

    # Static dependency fallback when graph edges haven't been built yet for a deal
    if not affected_metrics and fn in ("POST_ISSUE_SHARES", "CAP_PRICE"):
        affected_metrics.update({"M-01", "M-02"})
        affected_policies.update({"POL-02", "POL-04", "POL-05"})
        affected_ic_sections.update({"SEC-1", "SEC-7", "SEC-8"})
    elif not affected_metrics and fn in ("RESTATED_PAT", "REVENUE_FROM_OPS", "OPERATING_CASH_FLOW", "NET_OCF"):
        affected_metrics.update({"M-06", "M-11", "M-21"})
        affected_policies.update({"POL-03"})
        affected_ic_sections.update({"SEC-1", "SEC-5"})

    ds = conn.execute(
        "SELECT approval_status, lifecycle_stage FROM deal_state WHERE deal_id=?",
        (deal_id,),
    ).fetchone()
    prev_approval = str(ds["approval_status"] or "") if ds else ""
    prev_stage = str(ds["lifecycle_stage"] or "") if ds else ""
    revalidation_required = prev_approval.upper() in (
        "CHECKER_APPROVED",
        "CHECKER_APPROVED_WORKING",
        "DEVIATION_REVIEW_REQUIRED",
    ) or prev_stage.upper() in (
        "CHECKER_APPROVED_WORKING",
        "DEVIATION_REVIEW_REQUIRED",
        "IC_READY_PACKAGE",
    )

    return {
        "deal_id": deal_id,
        "trigger_field": fn,
        "trigger_period": per or "ALL",
        "seed_nodes": sorted(seed_nodes),
        "affected_metrics": sorted(affected_metrics),
        "affected_policies": sorted(affected_policies),
        "affected_ic_sections": sorted(affected_ic_sections),
        "affected_approvals": sorted(affected_approvals),
        "revalidation_required": revalidation_required,
        "previous_approval_status": prev_approval,
        "previous_lifecycle_stage": prev_stage,
        "computed_at_utc": datetime.now(timezone.utc).isoformat(),
    }

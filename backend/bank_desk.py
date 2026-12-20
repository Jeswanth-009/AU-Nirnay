from __future__ import annotations

import os
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Dict, List, Optional

import backend.db as db_mod

Q2 = Decimal("0.01")
APP_MODE = os.getenv("AU_APP_MODE", "DEMO").strip().upper()


def _d(val: Any, default: str = "0") -> Decimal:
    try:
        if val is None or str(val).strip() == "":
            return Decimal(default)
        return Decimal(str(val).replace(",", "").strip())
    except Exception:
        return Decimal(default)


def init_bank_desk_tables() -> None:
    conn = db_mod.get_conn()
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS bank_capital_config (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            paid_up_cap_reserves_cr TEXT NOT NULL,
            net_worth_cr TEXT NOT NULL,
            capital_funds_cr TEXT NOT NULL,
            sep_cme_existing_cr TEXT NOT NULL,
            existing_equity_portfolio_cr TEXT NOT NULL,
            policy_version TEXT NOT NULL,
            policy_verified_by_human INTEGER NOT NULL DEFAULT 0,
            policy_verified_by TEXT,
            policy_verified_at TEXT,
            policy_source_ref TEXT,
            provenance TEXT NOT NULL DEFAULT 'SANDBOX_SEED',
            as_of_utc TEXT,
            updated_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS bank_portfolio_exposures (
            exposure_id TEXT PRIMARY KEY,
            deal_id TEXT,
            issuer_name TEXT NOT NULL,
            category TEXT NOT NULL, -- EXISTING_EQUITY | MAINBOARD_IPO | SME_IPO
            committed_bid_cr TEXT NOT NULL,
            expected_allotment_cr TEXT NOT NULL DEFAULT '0.00',
            status TEXT NOT NULL DEFAULT 'ACTIVE', -- ACTIVE | RELEASED | ALLOTTED
            provenance TEXT NOT NULL DEFAULT 'SANDBOX_SEED',
            as_of_utc TEXT,
            updated_by TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )

    # Idempotent column migrations for existing DBs
    for tbl in ("bank_capital_config", "bank_portfolio_exposures"):
        cols = {r[1] for r in conn.execute(f"PRAGMA table_info({tbl})").fetchall()}
        if "provenance" not in cols:
            conn.execute(f"ALTER TABLE {tbl} ADD COLUMN provenance TEXT NOT NULL DEFAULT 'SANDBOX_SEED'")
        if "as_of_utc" not in cols:
            conn.execute(f"ALTER TABLE {tbl} ADD COLUMN as_of_utc TEXT")

    now = datetime.now(timezone.utc).isoformat()
    row = conn.execute("SELECT id FROM bank_capital_config WHERE id=1").fetchone()
    if not row and APP_MODE != "ENTERPRISE":
        conn.execute(
            """
            INSERT INTO bank_capital_config (
                id, paid_up_cap_reserves_cr, net_worth_cr, capital_funds_cr,
                sep_cme_existing_cr, existing_equity_portfolio_cr, policy_version,
                policy_verified_by_human, policy_source_ref, provenance, as_of_utc, updated_at
            ) VALUES (1, '19973.00', '19626.95', '21708.57', '902.71', '16.82',
                      'AU_INVESTMENT_POLICY_2026_REV1', 0, 'Unverified Provisional Config', 'SANDBOX_SEED', ?, ?)
            """,
            (now, now),
        )

    # Seed baseline desk exposures once in DEMO mode (never fabricate in ENTERPRISE mode)
    cnt = conn.execute("SELECT COUNT(*) FROM bank_portfolio_exposures").fetchone()[0]
    if cnt == 0 and APP_MODE != "ENTERPRISE":
        seed_items = [
            ("EXP-EQ-MPOWER", None, "M Power Microfinance Pvt Ltd", "EXISTING_EQUITY", "0.49", "0.49"),
            ("EXP-EQ-NPCI", None, "NPCI", "EXISTING_EQUITY", "15.45", "15.45"),
            ("EXP-EQ-IDPIC", None, "IDPIC", "EXISTING_EQUITY", "0.88", "0.88"),
            ("EXP-MB-HDFIRE", None, "HD Fire Protect Limited", "MAINBOARD_IPO", "1.84", "1.84"),
            ("EXP-MB-BONFIG", None, "Bonfiglioli Transmissions", "MAINBOARD_IPO", "1771.00", "0.00"),
            ("EXP-MB-SMT", None, "Sahajanand Medical Technologies", "MAINBOARD_IPO", "356.00", "0.00"),
            ("EXP-MB-ZETWERK", None, "Zetwerk Manufacturing Business", "MAINBOARD_IPO", "200.00", "0.00"),
        ]
        for eid, did, name, cat, bid, allot in seed_items:
            conn.execute(
                """
                INSERT INTO bank_portfolio_exposures (
                    exposure_id, deal_id, issuer_name, category,
                    committed_bid_cr, expected_allotment_cr, status, provenance, as_of_utc, updated_by, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'ACTIVE', 'SANDBOX_SEED', ?, 'system_seed', ?)
                """,
                (eid, did, name, cat, bid, allot, now, now),
            )
    conn.commit()
    conn.close()


def get_bank_desk_snapshot(exclude_deal_id: Optional[str] = None, conn: Optional[Any] = None) -> Dict[str, Any]:
    """
    Computes live AU Bank desk-wide capital ceilings and remaining headroom across
    all ACTIVE exposures, optionally excluding the current deal being simulated so
    its bid isn't double-counted.
    """
    owns_conn = conn is None
    if owns_conn:
        init_bank_desk_tables()
        conn = db_mod.get_conn()
    cfg_row = conn.execute("SELECT * FROM bank_capital_config WHERE id=1").fetchone()
    rows = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM bank_portfolio_exposures WHERE status='ACTIVE' ORDER BY category, issuer_name"
        ).fetchall()
    ]
    if owns_conn:
        conn.close()

    if not cfg_row:
        return {
            "bank_desk_provenance": "MISSING_CME_DATA",
            "capital_base": {
                "paid_up_cap_reserves_cr": "MISSING_CME_DATA",
                "net_worth_cr": "MISSING_CME_DATA",
                "capital_funds_cr": "MISSING_CME_DATA",
                "sep_cme_existing_cr": "MISSING_CME_DATA",
            },
            "limits_cr": {
                "agg_cme_40_cap": "0.00",
                "direct_cme_20_cap": "0.00",
                "mainboard_15_cap": "0.00",
                "single_scrip_10_cap": "0.00",
                "sme_1_5_cap": "0.00",
                "single_borrower_10_cap": "0.00",
                "group_borrower_15_cap": "0.00",
            },
            "active_exposures_cr": {
                "existing_equity": "0.00",
                "mainboard_pipeline": "0.00",
                "sme_pipeline": "0.00",
                "total_direct_pipeline": "0.00",
            },
            "available_headroom_cr": {
                "direct_cme_20": "0.00",
                "mainboard_15": "0.00",
                "sme_1_5": "0.00",
            },
            "policy_governance": {
                "policy_version": "UNVERIFIED",
                "policy_verified_by_human": False,
                "policy_verified_by": None,
                "policy_verified_at": None,
                "policy_source_ref": "Missing verified bank CME baseline",
            },
            "exposures": rows,
        }

    cfg = dict(cfg_row)
    prov = str(cfg.get("provenance") or "SANDBOX_SEED")

    puc_res = _d(cfg["paid_up_cap_reserves_cr"])
    nw = _d(cfg["net_worth_cr"])
    cap_funds = _d(cfg["capital_funds_cr"])
    sep_cme = _d(cfg["sep_cme_existing_cr"])

    active_other = [r for r in rows if not (exclude_deal_id and r.get("deal_id") == exclude_deal_id)]

    existing_eq = sum((_d(r["committed_bid_cr"]) for r in active_other if r["category"] == "EXISTING_EQUITY"), Decimal("0"))
    mb_pipeline = sum((_d(r["committed_bid_cr"]) for r in active_other if r["category"] == "MAINBOARD_IPO"), Decimal("0"))
    sme_pipeline = sum((_d(r["committed_bid_cr"]) for r in active_other if r["category"] == "SME_IPO"), Decimal("0"))
    total_direct_pipeline = existing_eq + mb_pipeline + sme_pipeline

    direct_20_cap = (puc_res * Decimal("0.20")).quantize(Q2, rounding=ROUND_HALF_UP)
    agg_40_cap = (puc_res * Decimal("0.40")).quantize(Q2, rounding=ROUND_HALF_UP)
    mb_15_cap = (nw * Decimal("0.15")).quantize(Q2, rounding=ROUND_HALF_UP)
    single_10_cap = (nw * Decimal("0.10")).quantize(Q2, rounding=ROUND_HALF_UP)
    sme_1_5_cap = (nw * Decimal("0.015")).quantize(Q2, rounding=ROUND_HALF_UP)
    sb_10_cap = (cap_funds * Decimal("0.10")).quantize(Q2, rounding=ROUND_HALF_UP)
    gb_15_cap = (cap_funds * Decimal("0.15")).quantize(Q2, rounding=ROUND_HALF_UP)

    return {
        "bank_desk_provenance": prov,
        "capital_base": {
            "paid_up_cap_reserves_cr": str(puc_res.quantize(Q2)),
            "net_worth_cr": str(nw.quantize(Q2)),
            "capital_funds_cr": str(cap_funds.quantize(Q2)),
            "sep_cme_existing_cr": str(sep_cme.quantize(Q2)),
        },
        "limits_cr": {
            "agg_cme_40_cap": str(agg_40_cap),
            "direct_cme_20_cap": str(direct_20_cap),
            "mainboard_15_cap": str(mb_15_cap),
            "single_scrip_10_cap": str(single_10_cap),
            "sme_1_5_cap": str(sme_1_5_cap),
            "single_borrower_10_cap": str(sb_10_cap),
            "group_borrower_15_cap": str(gb_15_cap),
        },
        "active_exposures_cr": {
            "existing_equity": str(existing_eq.quantize(Q2)),
            "mainboard_pipeline": str(mb_pipeline.quantize(Q2)),
            "sme_pipeline": str(sme_pipeline.quantize(Q2)),
            "total_direct_pipeline": str(total_direct_pipeline.quantize(Q2)),
        },
        "available_headroom_cr": {
            "direct_cme_20": str((direct_20_cap - total_direct_pipeline).quantize(Q2)),
            "mainboard_15": str((mb_15_cap - mb_pipeline).quantize(Q2)),
            "sme_1_5": str((sme_1_5_cap - sme_pipeline).quantize(Q2)),
        },
        "policy_governance": {
            "policy_version": cfg["policy_version"],
            "policy_verified_by_human": bool(cfg["policy_verified_by_human"]),
            "policy_verified_by": cfg["policy_verified_by"],
            "policy_verified_at": cfg["policy_verified_at"],
            "policy_source_ref": cfg["policy_source_ref"],
        },
        "exposures": rows,
    }


def upsert_deal_desk_exposure(
    deal_id: str,
    issuer_name: str,
    profile: str,
    committed_bid_cr: Decimal,
    expected_allotment_cr: Decimal,
    actor_id: str,
    status: str = "ACTIVE",
) -> Dict[str, Any]:
    """Commits or updates a deal's live bid on the shared Treasury Desk register."""
    init_bank_desk_tables()
    cat = "SME_IPO" if str(profile).upper() == "SME" else "MAINBOARD_IPO"
    eid = f"EXP-DEAL-{deal_id}"
    now = datetime.now(timezone.utc).isoformat()
    conn = db_mod.get_conn()
    conn.execute(
        """
        INSERT OR REPLACE INTO bank_portfolio_exposures (
            exposure_id, deal_id, issuer_name, category,
            committed_bid_cr, expected_allotment_cr, status, updated_by, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            eid,
            deal_id,
            issuer_name,
            cat,
            str(committed_bid_cr.quantize(Q2)),
            str(expected_allotment_cr.quantize(Q2)),
            status.upper(),
            actor_id,
            now,
        ),
    )
    conn.commit()
    conn.close()
    return get_bank_desk_snapshot()


def verify_bank_policy_by_checker(
    checker_id: str,
    policy_version: str,
    policy_source_ref: str,
) -> Dict[str, Any]:
    """Authenticated Checker sign-off transitioning policy_verified_by_human from provisional (0) to verified (1)."""
    init_bank_desk_tables()
    now = datetime.now(timezone.utc).isoformat()
    conn = db_mod.get_conn()
    conn.execute(
        """
        UPDATE bank_capital_config
        SET policy_version=?, policy_verified_by_human=1,
            policy_verified_by=?, policy_verified_at=?, policy_source_ref=?, updated_at=?
        WHERE id=1
        """,
        (policy_version.strip(), checker_id, now, policy_source_ref.strip(), now),
    )
    conn.commit()
    conn.close()
    return get_bank_desk_snapshot()

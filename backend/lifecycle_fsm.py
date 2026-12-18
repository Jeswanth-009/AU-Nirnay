from __future__ import annotations

from typing import Dict, Set, Tuple

STAGES = (
    "DRAFT_INGESTED",
    "EXTRACTION_VERIFIED",
    "MAKER_SUBMITTED",
    "RETURNED_FOR_CORRECTION",
    "CHECKER_APPROVED_WORKING",
    "DEVIATION_REVIEW_REQUIRED",
    "IC_READY_PACKAGE",
)

ALLOWED_TRANSITIONS: Dict[str, Set[str]] = {
    "DRAFT_INGESTED":            {"EXTRACTION_VERIFIED"},
    "EXTRACTION_VERIFIED":       {"MAKER_SUBMITTED", "DRAFT_INGESTED"},
    "MAKER_SUBMITTED":           {"CHECKER_APPROVED_WORKING", "DEVIATION_REVIEW_REQUIRED", "RETURNED_FOR_CORRECTION"},
    "RETURNED_FOR_CORRECTION":   {"EXTRACTION_VERIFIED", "MAKER_SUBMITTED"},
    "CHECKER_APPROVED_WORKING":  {"IC_READY_PACKAGE", "RETURNED_FOR_CORRECTION"},
    "DEVIATION_REVIEW_REQUIRED": {"IC_READY_PACKAGE", "RETURNED_FOR_CORRECTION"},
    "IC_READY_PACKAGE":          {"RETURNED_FOR_CORRECTION"},
}

TRANSITION_ROLES: Dict[str, Set[str]] = {
    "EXTRACTION_VERIFIED":       {"MAKER", "CHECKER"},
    "MAKER_SUBMITTED":           {"MAKER"},
    "RETURNED_FOR_CORRECTION":   {"CHECKER"},
    "CHECKER_APPROVED_WORKING":  {"CHECKER"},
    "DEVIATION_REVIEW_REQUIRED": {"CHECKER"},
    "IC_READY_PACKAGE":          {"CHECKER"},
}


def validate_stage_transition(
    current_stage: str,
    target_stage: str,
    actor_role: str,
    *,
    rhp_count: int,
    open_critical_conflicts: int,
    policy_overall_status: str,
    maker_username: str = "",
    actor_username: str = "",
    rationale: str = "",
) -> Tuple[bool, str]:
    cur = (current_stage or "DRAFT_INGESTED").strip().upper()
    tgt = (target_stage or "").strip().upper()
    role = (actor_role or "").strip().upper()

    if tgt not in STAGES:
        return False, f"Unknown lifecycle stage '{tgt}'."
    if tgt not in ALLOWED_TRANSITIONS.get(cur, set()):
        return False, f"Illegal lifecycle transition: '{cur}' -> '{tgt}'. Allowed next stages: {sorted(ALLOWED_TRANSITIONS.get(cur, set()))}."
    if role not in TRANSITION_ROLES.get(tgt, set()):
        return False, f"Role '{role}' is not permitted to transition deal to '{tgt}'."

    if tgt == "EXTRACTION_VERIFIED" and rhp_count < 1:
        return False, "Cannot mark EXTRACTION_VERIFIED: at least one RHP document must be ingested."
    if tgt == "MAKER_SUBMITTED" and open_critical_conflicts > 0:
        return False, f"Cannot submit draft: {open_critical_conflicts} critical unresolved source conflicts remain open."
    if tgt in ("CHECKER_APPROVED_WORKING", "DEVIATION_REVIEW_REQUIRED"):
        if maker_username and actor_username and maker_username == actor_username:
            return False, "4-Eyes Violation: Maker cannot review or approve their own submission."
    if tgt == "CHECKER_APPROVED_WORKING" and policy_overall_status.upper() in ("BLOCKED", "FAIL"):
        return False, "Cannot enter CHECKER_APPROVED_WORKING while policy status is BLOCKED/FAIL; use DEVIATION_REVIEW_REQUIRED."
    if tgt in ("DEVIATION_REVIEW_REQUIRED", "RETURNED_FOR_CORRECTION") and len(rationale.strip()) < 15:
        return False, f"Transition to '{tgt}' requires a documented rationale (>=15 characters)."

    return True, "OK"

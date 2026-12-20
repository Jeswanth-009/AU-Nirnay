from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional

from fastapi import Depends, Header, HTTPException, Query, UploadFile, status

from backend.db import get_conn

AU_APP_MODE = os.getenv("AU_APP_MODE", "DEMO").strip().upper()
if AU_APP_MODE not in ("DEMO", "ENTERPRISE"):
    raise RuntimeError(f"Invalid AU_APP_MODE='{AU_APP_MODE}'. Expected 'DEMO' or 'ENTERPRISE'.")

JWT_SECRET = os.environ.get("AU_JWT_SECRET", "").strip()
if AU_APP_MODE == "ENTERPRISE":
    if not JWT_SECRET or len(JWT_SECRET) < 32 or JWT_SECRET.startswith("dev-") or "changeme" in JWT_SECRET.lower():
        raise RuntimeError(
            "AU_APP_MODE=ENTERPRISE requires a strong AU_JWT_SECRET (>=32 chars) via environment variable. Refusing to start."
        )
elif not JWT_SECRET:
    JWT_SECRET = "au-nirnay-local-demo-secret-do-not-use-in-prod-2026"

JWT_TTL_SECONDS = int(os.environ.get("AU_JWT_TTL_SECONDS", "28800"))  # 8 hours
MAX_UPLOAD_BYTES = int(os.environ.get("AU_MAX_UPLOAD_MB", "50")) * 1024 * 1024

ALLOWED_UPLOAD_EXTENSIONS = {".pdf", ".xlsx", ".docx", ".pptx", ".csv", ".json"}
OFFICE_ZIP_EXTENSIONS = {".xlsx", ".docx", ".pptx"}

DEFAULT_BANK_ACCOUNTS = [
    ("maker_dcm_01", "MAKER", "DCM Analyst (Maker)", "*", os.environ.get("AU_MAKER_PASS", "AU-Maker#2026")),
    ("checker_dcm_02", "CHECKER", "Market Risk / TMO (Checker)", "*", os.environ.get("AU_CHECKER_PASS", "AU-Checker#2026")),
    ("auditor_acb_01", "AUDITOR_READONLY", "ACB Internal Auditor (RO)", "*", os.environ.get("AU_AUDITOR_PASS", "AU-Auditor#2026")),
]


@dataclass(frozen=True)
class AuthUser:
    actor_id: str
    role: str
    display_name: str
    deal_scope: str
    jti: str
    exp: int


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(data: str) -> bytes:
    pad = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + pad)


def hash_password(password: str, salt: Optional[str] = None) -> str:
    s = salt or secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), s.encode("utf-8"), 120_000)
    return f"pbkdf2_sha256${s}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        algo, salt, expected_hex = stored_hash.split("$", 2)
        if algo != "pbkdf2_sha256":
            return False
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 120_000)
        return hmac.compare_digest(dk.hex(), expected_hex)
    except Exception:
        return False


def init_auth_tables() -> None:
    conn = get_conn()
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS auth_users (
            actor_id TEXT PRIMARY KEY,
            role TEXT NOT NULL,
            display_name TEXT NOT NULL,
            deal_scope TEXT NOT NULL DEFAULT '*',
            password_hash TEXT NOT NULL,
            is_active INTEGER NOT NULL DEFAULT 1
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS revoked_tokens (
            jti TEXT PRIMARY KEY,
            revoked_at INTEGER NOT NULL,
            exp INTEGER NOT NULL
        )
        """
    )
    if AU_APP_MODE != "ENTERPRISE":
        for actor_id, role, display_name, scope, plain_pw in DEFAULT_BANK_ACCOUNTS:
            existing = conn.execute("SELECT actor_id FROM auth_users WHERE actor_id=?", (actor_id,)).fetchone()
            if not existing:
                conn.execute(
                    """
                    INSERT INTO auth_users (actor_id, role, display_name, deal_scope, password_hash, is_active)
                    VALUES (?, ?, ?, ?, ?, 1)
                    """,
                    (actor_id, role, display_name, scope, hash_password(plain_pw)),
                )
    conn.commit()
    conn.close()


def create_access_token(user_row: dict, ttl_seconds: int = JWT_TTL_SECONDS) -> tuple[str, int, str]:
    now = int(time.time())
    exp = now + ttl_seconds
    jti = secrets.token_hex(16)
    header = {"alg": "HS256", "typ": "JWT"}
    payload = {
        "sub": user_row["actor_id"],
        "role": user_row["role"],
        "name": user_row["display_name"],
        "scope": user_row.get("deal_scope", "*"),
        "iat": now,
        "exp": exp,
        "jti": jti,
    }
    h_b64 = _b64url_encode(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    p_b64 = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{h_b64}.{p_b64}".encode("ascii")
    sig = hmac.new(JWT_SECRET.encode("utf-8"), signing_input, hashlib.sha256).digest()
    token = f"{h_b64}.{p_b64}.{_b64url_encode(sig)}"
    return token, exp, jti


def authenticate_user(username: str, password: str) -> Optional[dict]:
    init_auth_tables()
    conn = get_conn()
    row = conn.execute(
        "SELECT actor_id, role, display_name, deal_scope, password_hash, is_active FROM auth_users WHERE actor_id=?",
        (username.strip(),),
    ).fetchone()
    conn.close()
    if not row or not row["is_active"]:
        return None
    if not verify_password(password, row["password_hash"]):
        return None
    return dict(row)


def revoke_token(jti: str, exp: int) -> None:
    init_auth_tables()
    conn = get_conn()
    now = int(time.time())
    conn.execute("DELETE FROM revoked_tokens WHERE exp < ?", (now,))
    conn.execute(
        "INSERT OR REPLACE INTO revoked_tokens (jti, revoked_at, exp) VALUES (?, ?, ?)",
        (jti, now, exp),
    )
    conn.commit()
    conn.close()


def decode_and_verify_token(token: str) -> AuthUser:
    try:
        parts = token.strip().split(".")
        if len(parts) != 3:
            raise ValueError("Malformed JWT")
        h_b64, p_b64, sig_b64 = parts
        signing_input = f"{h_b64}.{p_b64}".encode("ascii")
        expected_sig = hmac.new(JWT_SECRET.encode("utf-8"), signing_input, hashlib.sha256).digest()
        actual_sig = _b64url_decode(sig_b64)
        if not hmac.compare_digest(expected_sig, actual_sig):
            raise ValueError("Invalid signature")

        header = json.loads(_b64url_decode(h_b64).decode("utf-8"))
        if header.get("alg") != "HS256":
            raise ValueError("Unsupported algorithm")

        payload = json.loads(_b64url_decode(p_b64).decode("utf-8"))
        if payload.get("scope") == "media":
            raise ValueError("Media tokens cannot be used as session credentials")
        now = int(time.time())
        if int(payload.get("exp", 0)) < now:
            raise ValueError("Token expired")

        jti = str(payload.get("jti", ""))
        sub = str(payload.get("sub", ""))
        role = str(payload.get("role", "")).upper()
        if not jti or not sub or role not in ("MAKER", "CHECKER", "AUDITOR_READONLY"):
            raise ValueError("Incomplete token claims")

        init_auth_tables()
        conn = get_conn()
        revoked = conn.execute("SELECT 1 FROM revoked_tokens WHERE jti=?", (jti,)).fetchone()
        user_row = conn.execute(
            "SELECT actor_id, role, display_name, deal_scope, is_active FROM auth_users WHERE actor_id=?",
            (sub,),
        ).fetchone()
        conn.close()
        if revoked:
            raise ValueError("Token revoked")
        if not user_row or not user_row["is_active"]:
            raise ValueError("Account inactive")

        return AuthUser(
            actor_id=user_row["actor_id"],
            role=user_row["role"].upper(),
            display_name=user_row["display_name"],
            deal_scope=user_row["deal_scope"],
            jti=jti,
            exp=int(payload["exp"]),
        )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Authentication failed: {exc}",
            headers={"WWW-Authenticate": "Bearer"},
        )


def _extract_bearer(authorization: Optional[str]) -> Optional[str]:
    if not authorization:
        return None
    parts = authorization.strip().split(" ", 1)
    if len(parts) == 2 and parts[0].lower() == "bearer" and parts[1].strip():
        return parts[1].strip()
    return None


def get_current_user(
    authorization: Optional[str] = Header(None),
) -> AuthUser:
    """Strict Bearer-JWT dependency for all JSON/write API routes. Ignores X-Actor-Id / X-Actor-Role."""
    token = _extract_bearer(authorization)
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing Bearer token. Authenticate via POST /api/v1/auth/login.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return decode_and_verify_token(token)


def create_media_token(
    user: AuthUser,
    deal_id: str,
    resource_type: str,
    resource_id: str,
    ttl_sec: int = 60,
) -> str:
    now = int(time.time())
    payload = {
        "sub": user.actor_id,
        "role": user.role,
        "name": user.display_name,
        "deal_scope": user.deal_scope,
        "scope": "media",
        "deal_id": deal_id,
        "resource_type": resource_type,
        "resource_id": resource_id,
        "iat": now,
        "exp": now + ttl_sec,
        "jti": f"media-{uuid.uuid4().hex}",
    }
    h_b64 = _b64url_encode(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode("utf-8"))
    p_b64 = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{h_b64}.{p_b64}".encode("ascii")
    sig = hmac.new(JWT_SECRET.encode("utf-8"), signing_input, hashlib.sha256).digest()
    return f"{h_b64}.{p_b64}.{_b64url_encode(sig)}"


def decode_raw_jwt_claims(token: str) -> dict:
    parts = token.strip().split(".")
    if len(parts) != 3:
        raise ValueError("Malformed JWT")
    h_b64, p_b64, sig_b64 = parts
    signing_input = f"{h_b64}.{p_b64}".encode("ascii")
    expected_sig = hmac.new(JWT_SECRET.encode("utf-8"), signing_input, hashlib.sha256).digest()
    actual_sig = _b64url_decode(sig_b64)
    if not hmac.compare_digest(expected_sig, actual_sig):
        raise ValueError("Invalid signature")
    header = json.loads(_b64url_decode(h_b64).decode("utf-8"))
    if header.get("alg") != "HS256":
        raise ValueError("Unsupported algorithm")
    payload = json.loads(_b64url_decode(p_b64).decode("utf-8"))
    if int(payload.get("exp", 0)) < int(time.time()):
        raise ValueError("Token expired")
    return payload


def verify_media_token(
    token: str,
    expected_deal_id: str,
    expected_type: str,
    expected_resource_id: str,
) -> AuthUser:
    try:
        claims = decode_raw_jwt_claims(token)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Invalid media token: {exc}",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if claims.get("scope") != "media":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="General session tokens are not allowed in URL query parameters; request a 60s media token.",
        )
    if expected_deal_id != "*" and claims.get("deal_id") != expected_deal_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Media token deal scope mismatch.")
    if claims.get("resource_type") != expected_type:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Media token resource_type mismatch.")
    if expected_resource_id != "*" and claims.get("resource_id") != expected_resource_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Media token not valid for this specific resource.")
    init_auth_tables()
    conn = get_conn()
    try:
        account = conn.execute("SELECT actor_id, role, display_name, deal_scope, is_active FROM auth_users WHERE actor_id=?", (claims.get("sub"),)).fetchone()
    finally:
        conn.close()
    if not account or not account["is_active"]:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Account inactive or unavailable.")
    return AuthUser(
        actor_id=account["actor_id"],
        role=account["role"].upper(),
        display_name=account["display_name"],
        deal_scope=account["deal_scope"],
        jti=str(claims["jti"]),
        exp=int(claims["exp"]),
    )


def get_current_user_for_media(
    authorization: Optional[str] = Header(None),
    media_token: Optional[str] = Query(None),
    token: Optional[str] = Query(None),
    expected_deal_id: str = "*",
    expected_type: str = "download",
    expected_resource_id: str = "*",
) -> AuthUser:
    """
    Authenticated dependency for media/downloads:
    accepts Authorization: Bearer <session_jwt> OR short-lived ?media_token=<60s_scoped_jwt>.
    Rejects general session JWTs passed in ?media_token= or ?token= with HTTP 403.
    """
    bearer = _extract_bearer(authorization)
    if bearer:
        return decode_and_verify_token(bearer)
    raw_mt = (media_token or token or "").strip()
    if not raw_mt:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required to access protected bank files/crops.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return verify_media_token(raw_mt, expected_deal_id, expected_type, expected_resource_id)


AUDITOR_REDACTED_KEYS = {
    "paid_up_cap_reserves_cr",
    "paid_up_capital_reserves_cr",
    "net_worth_cr",
    "capital_funds_cr",
    "tier1_capital_cr",
    "sep_cme_existing_cr",
    "existing_cme_cr",
    "existing_equity",
    "mainboard_pipeline",
    "sme_pipeline",
    "total_direct_pipeline",
    "direct_cme_pipeline_cr",
    "mainboard_pipeline_cr",
    "active_pipeline_cr",
    "committed_bid_cr",
    "expected_allotment_cr",
    "committed_exposure_cr",
    "proposed_bid_cr",
    "remaining_headroom_cr",
    "direct_cme_20",
    "mainboard_15",
    "sme_1_5",
    "internal_limit_cr",
    "agg_cme_40_cap",
    "direct_cme_20_cap",
    "mainboard_15_cap",
    "single_scrip_10_cap",
    "sme_1_5_cap",
    "single_borrower_10_cap",
    "group_borrower_15_cap",
    "pipeline_deals",
    "counterparty_exposures",
    "internal_notes",
}


def redact_for_role(payload: Any, role: str) -> Any:
    """Enforces server-side confidentiality masking BEFORE JSON serialization."""
    if str(role or "").upper() != "AUDITOR_READONLY":
        return payload
    if isinstance(payload, dict):
        out: dict = {}
        is_restricted = str(payload.get("confidentiality", "")).upper() in (
            "RESTRICTED",
            "CONFIDENTIAL",
            "INTERNAL_BANK",
            "INTERNAL_RESTRICTED",
        )
        for k, v in payload.items():
            kl = k.lower()
            if kl in AUDITOR_REDACTED_KEYS:
                out[k] = "[REDACTED]"
            elif is_restricted and kl in ("raw_value", "normalized_value", "snippet", "clause_text", "value_display", "display_value"):
                out[k] = "[REDACTED]"
            else:
                out[k] = redact_for_role(v, role)
        return out
    if isinstance(payload, list):
        return [redact_for_role(item, role) for item in payload]
    return payload


def require_roles(*allowed_roles: str) -> Callable[[AuthUser], AuthUser]:
    allowed = {r.upper() for r in allowed_roles}

    def _guard(user: AuthUser = Depends(get_current_user)) -> AuthUser:
        if user.role not in allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Role '{user.role}' is not permitted for this action. Required: {sorted(allowed)}.",
            )
        return user

    return _guard


def assert_deal_access(user: AuthUser, deal_id: str) -> None:
    if user.deal_scope == "*":
        return
    allowed_deals = {d.strip() for d in user.deal_scope.split(",") if d.strip()}
    if deal_id not in allowed_deals:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Actor '{user.actor_id}' does not have deal-level permission for '{deal_id}'.",
        )


def assert_confidentiality_access(user: AuthUser, confidentiality: str) -> None:
    conf = str(confidentiality or "PUBLIC").upper()
    if user.role == "AUDITOR_READONLY" and conf in ("RESTRICTED", "CONFIDENTIAL", "INTERNAL_RESTRICTED", "INTERNAL_BANK"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="AUDITOR_READONLY cannot download raw RESTRICTED/CONFIDENTIAL source files.",
        )


async def read_validated_upload(file: UploadFile, max_bytes: Optional[int] = None) -> tuple[str, bytes]:
    """
    Streams an upload in 1 MB chunks, enforcing:
      1. Strict filename sanitization (no path traversal) & extension allowlist
      2. Hard max upload size (default 50 MB -> HTTP 413)
      3. File magic-byte signature validation (%PDF-, PK zip, UTF-8 CSV/JSON -> HTTP 400)
    """
    limit_bytes = MAX_UPLOAD_BYTES if max_bytes is None else max_bytes
    safe_name = Path(file.filename or "").name
    if not safe_name or safe_name in (".", ".."):
        raise HTTPException(status_code=400, detail="Invalid upload filename.")

    ext = Path(safe_name).suffix.lower()
    if ext not in ALLOWED_UPLOAD_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported file extension '{ext}'. Allowed: {sorted(ALLOWED_UPLOAD_EXTENSIONS)}.",
        )

    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await file.read(1024 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if total > limit_bytes:
            raise HTTPException(
                status_code=413,
                detail=f"Upload exceeds maximum limit of {max(1, limit_bytes // (1024 * 1024))} MB.",
            )
        chunks.append(chunk)

    data = b"".join(chunks)
    if not data:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")

    if ext == ".pdf" and not data.startswith(b"%PDF-"):
        raise HTTPException(status_code=400, detail="Invalid PDF signature (missing %PDF- magic header).")
    if ext in OFFICE_ZIP_EXTENSIONS and not data.startswith(b"PK\x03\x04"):
        raise HTTPException(status_code=400, detail=f"Invalid Office OpenXML signature for {ext}.")
    if ext == ".json":
        try:
            json.loads(data.decode("utf-8"))
        except Exception:
            raise HTTPException(status_code=400, detail="Invalid UTF-8 JSON upload.")
    if ext == ".csv":
        try:
            data.decode("utf-8")
        except UnicodeDecodeError:
            raise HTTPException(status_code=400, detail="Invalid UTF-8 CSV upload.")

    return safe_name, data

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from fastapi import Depends, Header, HTTPException, Query, UploadFile, status

from backend.db import get_conn

JWT_SECRET = os.environ.get("AU_JWT_SECRET", "au-nirnay-local-dev-secret-set-env-in-prod")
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


def get_current_user_for_media(
    authorization: Optional[str] = Header(None),
    token: Optional[str] = Query(None),
) -> AuthUser:
    """
    Authenticated dependency for browser-rendered media/downloads (<img> crops, PDF.js, file downloads):
    accepts Authorization: Bearer <jwt> OR signed ?token=<jwt> (verified against HS256 + expiry + revocation).
    """
    raw = _extract_bearer(authorization) or (token.strip() if token else None)
    if not raw:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required to access protected bank files/crops.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return decode_and_verify_token(raw)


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
    if user.role == "AUDITOR_READONLY" and conf in ("RESTRICTED", "CONFIDENTIAL", "INTERNAL_RESTRICTED"):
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

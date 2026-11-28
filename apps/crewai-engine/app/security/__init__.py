"""
security — Auth verification, rate limiting (slowapi), cryptographic OTP/token helpers,
and Phase 3 voice/SHC security guards (`voice_guards.py`).

Spec §3.4:
  - All endpoints verify Authorization: Bearer <Firebase ID Token> via verify_id_token
  - NO static Demo Service Header allowed
  - Anonymous Firebase Auth tokens are permitted STRICTLY when target records have is_demo == true
  - Per-UID and per-IP rate limiting via slowapi (5 simulations/min, 20 tool calls/min)
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from typing import Any

from fastapi import Header, HTTPException, Request
from google.auth.transport import requests as google_auth_requests
from google.oauth2 import id_token as google_id_token
from slowapi import Limiter
from slowapi.util import get_remote_address

from app.config import settings
from app.firebase_client import verify_app_check_token, verify_id_token

CLOUD_TASKS_AUTH_TYPES = frozenset({"cloud_tasks_oidc", "cloud_tasks_secret"})
_GOOGLE_AUTH_REQUEST = google_auth_requests.Request()


def _constant_time_equal(provided: str | None, expected: str) -> bool:
    if not expected or provided is None:
        return False
    return hmac.compare_digest(provided.strip(), expected.strip())


def verify_google_oidc_token(token: str, audience: str | None = None) -> dict[str, Any]:
    """Verify a Google-signed OIDC ID token (e.g., dispatched by Cloud Tasks)."""
    return dict(google_id_token.verify_oauth2_token(token, _GOOGLE_AUTH_REQUEST, audience=audience))


def _authenticate_cloud_tasks_oidc(token_str: str) -> dict[str, Any] | None:
    """
    Validate a Google Cloud Tasks OIDC token when TASKS_INVOKER_SA_EMAIL and/or
    CLOUD_TASKS_AUDIENCE is configured. Returns synthetic service claims or None.
    """
    expected_sa = settings.TASKS_INVOKER_SA_EMAIL
    expected_aud = settings.CLOUD_TASKS_AUDIENCE
    if not expected_sa and not expected_aud:
        return None

    claims = verify_google_oidc_token(token_str, audience=expected_aud or None)
    if expected_sa:
        email = str(claims.get("email") or "").strip().lower()
        if not claims.get("email_verified") or email != expected_sa.lower():
            raise HTTPException(status_code=401, detail="Cloud Tasks OIDC email mismatch.")

    principal = str(claims.get("email") or claims.get("sub") or "cloud-tasks")
    return {
        "uid": f"service:cloud-tasks:{principal}",
        "email": claims.get("email"),
        "auth_type": "cloud_tasks_oidc",
        "firebase": {"sign_in_provider": "service_account"},
    }


def extract_bearer_token(authorization: str | None) -> str:
    """Extract JWT from 'Authorization: Bearer <token>' header."""
    if not authorization:
        raise HTTPException(status_code=401, detail="Missing Authorization header.")
    parts = authorization.split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
        raise HTTPException(status_code=401, detail="Authorization must be 'Bearer <token>'.")
    return parts[1].strip()


def _rate_limit_key(request: Request) -> str:
    """
    Derive slowapi rate-limit bucket key:
      - Uses 'uid:<uid>' when valid Firebase Bearer token is supplied (caches on request.state).
      - Uses 'service:cloud-tasks' for verified internal Cloud Tasks callers on /simulate.
      - Falls back to 'ip:<remote_address>' otherwise.
    """
    cached = getattr(request.state, "decoded_token", None)
    if isinstance(cached, dict) and cached.get("uid"):
        return f"uid:{cached['uid']}"

    if request.url.path == "/simulate":
        secret_header = request.headers.get("x-internal-tasks-secret") or request.headers.get(
            "X-Internal-Tasks-Secret"
        )
        if secret_header and _constant_time_equal(secret_header, settings.INTERNAL_TASKS_SECRET):
            claims = {
                "uid": "service:cloud-tasks-secret",
                "auth_type": "cloud_tasks_secret",
                "firebase": {"sign_in_provider": "service_account"},
            }
            request.state.decoded_token = claims
            return "uid:service:cloud-tasks-secret"

    auth_header = request.headers.get("authorization") or request.headers.get("Authorization")
    if auth_header:
        parts = auth_header.split(" ", 1)
        if len(parts) == 2 and parts[0].lower() == "bearer" and parts[1].strip():
            token_str = parts[1].strip()
            try:
                decoded = verify_id_token(token_str)
                request.state.decoded_token = decoded
                uid = decoded.get("uid")
                if uid:
                    return f"uid:{uid}"
            except Exception:
                if request.url.path == "/simulate":
                    try:
                        oidc_claims = _authenticate_cloud_tasks_oidc(token_str)
                        if oidc_claims:
                            request.state.decoded_token = oidc_claims
                            return f"uid:{oidc_claims['uid']}"
                    except Exception:
                        pass

    return f"ip:{get_remote_address(request)}"


limiter = Limiter(key_func=_rate_limit_key)


def get_verified_user(
    request: Request,
    authorization: str | None = Header(default=None, description="Bearer <Firebase_ID_Token>"),
) -> dict[str, Any]:
    """Verify Firebase ID token, reusing pre-decoded token cached during rate-limit key lookup."""
    cached = getattr(request.state, "decoded_token", None)
    if (
        isinstance(cached, dict)
        and cached.get("uid")
        and cached.get("auth_type") not in CLOUD_TASKS_AUTH_TYPES
    ):
        return cached

    token_str = extract_bearer_token(authorization)
    try:
        decoded = verify_id_token(token_str)
    except Exception as exc:
        raise HTTPException(status_code=401, detail="Invalid or expired Firebase token.") from exc

    if not isinstance(decoded, dict) or not decoded.get("uid"):
        raise HTTPException(status_code=401, detail="Decoded token missing uid.")

    request.state.decoded_token = decoded
    return decoded


def get_simulate_caller(
    request: Request,
    authorization: str | None = Header(
        default=None, description="Bearer <Firebase_ID_Token or Cloud Tasks OIDC Token>"
    ),
    x_internal_tasks_secret: str | None = Header(
        default=None, alias="X-Internal-Tasks-Secret"
    ),
) -> dict[str, Any]:
    """
    Authenticate POST /simulate callers:
      1. Firebase Auth ID token (interactive manual or demo triggers)
      2. Cloud Tasks OIDC ID token or X-Internal-Tasks-Secret (auto_bid_debounce only)
    """
    cached = getattr(request.state, "decoded_token", None)
    if isinstance(cached, dict) and cached.get("uid"):
        return cached

    if x_internal_tasks_secret is not None:
        if _constant_time_equal(x_internal_tasks_secret, settings.INTERNAL_TASKS_SECRET):
            claims = {
                "uid": "service:cloud-tasks-secret",
                "auth_type": "cloud_tasks_secret",
                "firebase": {"sign_in_provider": "service_account"},
            }
            request.state.decoded_token = claims
            return claims
        raise HTTPException(status_code=401, detail="Invalid internal Cloud Tasks secret.")

    token_str = extract_bearer_token(authorization)
    try:
        decoded = verify_id_token(token_str)
        if isinstance(decoded, dict) and decoded.get("uid"):
            request.state.decoded_token = decoded
            return decoded
    except Exception:
        pass

    try:
        oidc_claims = _authenticate_cloud_tasks_oidc(token_str)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=401, detail="Invalid or expired Cloud Tasks OIDC token.") from exc

    if oidc_claims:
        request.state.decoded_token = oidc_claims
        return oidc_claims

    raise HTTPException(status_code=401, detail="Invalid or expired Firebase token.")


def is_anonymous_token(decoded_token: dict[str, Any]) -> bool:
    """Return True if Firebase token originates from anonymous sign-in."""
    firebase_claim = decoded_token.get("firebase") or {}
    return firebase_claim.get("sign_in_provider") == "anonymous"


def is_cloud_tasks_token(decoded_token: dict[str, Any]) -> bool:
    """Return True if caller authenticated as an internal Cloud Tasks service principal."""
    return decoded_token.get("auth_type") in CLOUD_TASKS_AUTH_TYPES


def verify_app_check_header(x_firebase_appcheck: str | None) -> dict[str, Any] | None:
    """
    Enforce X-Firebase-AppCheck when APP_CHECK_ENFORCED=true (Cloud Run production).
    Locally (APP_CHECK_ENFORCED=false), skips cleanly so localhost & pytest are unblocked.
    """
    if not settings.APP_CHECK_ENFORCED:
        return None
    if not x_firebase_appcheck or not x_firebase_appcheck.strip():
        raise HTTPException(status_code=401, detail="Missing X-Firebase-AppCheck token.")
    try:
        return verify_app_check_token(x_firebase_appcheck.strip())
    except Exception as exc:
        raise HTTPException(status_code=401, detail="Invalid or expired App Check token.") from exc


def require_app_check(
    x_firebase_appcheck: str | None = Header(default=None, alias="X-Firebase-AppCheck"),
) -> dict[str, Any] | None:
    """FastAPI dependency enforcing App Check on interactive client endpoints when enabled."""
    return verify_app_check_header(x_firebase_appcheck)


def enforce_demo_access(
    decoded_token: dict[str, Any],
    target_is_demo: bool,
    target_demo_owner_uid: str | None = None,
) -> None:
    """
    Enforce v3.0 per-session realm isolation:
      - Cloud Tasks service callers may process either realm.
      - Anonymous sessions can access ONLY is_demo=True docs owned by their uid (when demo_owner_uid is set).
      - Non-anonymous real users cannot act on is_demo=True docs.
    """
    if is_cloud_tasks_token(decoded_token):
        return

    caller_uid = str(decoded_token.get("uid") or "")
    is_anon = is_anonymous_token(decoded_token)

    if is_anon:
        if not bool(target_is_demo):
            raise HTTPException(
                status_code=403,
                detail="Anonymous demo sessions are strictly limited to is_demo=true records.",
            )
        if target_demo_owner_uid and target_demo_owner_uid != caller_uid:
            raise HTTPException(
                status_code=403,
                detail="Cross-session demo access forbidden: demo_owner_uid mismatch.",
            )
    elif bool(target_is_demo):
        raise HTTPException(
            status_code=403,
            detail="Non-anonymous accounts cannot mutate or simulate is_demo=true records.",
        )


def enforce_same_demo_realm(
    records: list[tuple[str, dict[str, Any]]],
) -> None:
    """
    Reject (403) any cross-mixing of is_demo=true and is_demo=false documents,
    or mismatched demo_owner_uid values across linked records.
    """
    if not records:
        return
    flags = {bool(data.get("is_demo", False)) for _, data in records}
    if len(flags) > 1:
        raise HTTPException(
            status_code=403,
            detail="Cross-realm mixing of is_demo=true and is_demo=false documents is forbidden.",
        )
    if next(iter(flags)):
        owners = {
            data.get("demo_owner_uid")
            for _, data in records
            if data.get("demo_owner_uid") is not None
        }
        if len(owners) > 1:
            raise HTTPException(
                status_code=403,
                detail="Cross-session mixing of demo_owner_uid values is forbidden.",
            )


def generate_otp_pin() -> str:
    """Generate a cryptographically random 4-digit PIN (1000..9999)."""
    return str(secrets.randbelow(9000) + 1000)


def hash_otp_pin(pin: str) -> str:
    """Create a salted SHA-256 hash formatted as '<salt>$<hex_digest>'."""
    salt = secrets.token_hex(8)
    digest = hashlib.sha256(f"{salt}:{pin.strip()}".encode("utf-8")).hexdigest()
    return f"{salt}${digest}"


def verify_otp_pin(pin: str, stored_hash: str | None) -> bool:
    """Constant-time verification against a salted SHA-256 OTP hash."""
    if not stored_hash or "$" not in stored_hash:
        return False
    salt, expected_digest = stored_hash.split("$", 1)
    candidate_digest = hashlib.sha256(f"{salt}:{pin.strip()}".encode("utf-8")).hexdigest()
    return hmac.compare_digest(candidate_digest, expected_digest)


def generate_telegram_token() -> tuple[str, str]:
    """Return (plaintext_token, sha256_hash) for single-use Telegram deep-link binding."""
    token = secrets.token_urlsafe(24)
    return token, hash_telegram_token(token)


def hash_telegram_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def verify_webhook_secret(provided: str | None, expected: str) -> bool:
    """Constant-time verification of X-Bot-Webhook-Secret header."""
    return _constant_time_equal(provided, expected)

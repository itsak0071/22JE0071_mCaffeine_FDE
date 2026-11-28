"""Private PDF storage in Supabase Storage.

The bucket is private and the secret key stays on the server. A browser only gets
a signed link that expires quickly, after the access check in the route.
"""

import logging
import os
import re

import httpx
from fastapi import HTTPException

logger = logging.getLogger("app.storage")

MAX_PDF_BYTES = 5 * 1024 * 1024
LINK_SECONDS = 60


def _settings() -> tuple[str, str, str]:
    url = os.environ.get("SUPABASE_URL", "").strip().rstrip("/")
    key = os.environ.get("SUPABASE_SECRET_KEY", "").strip()
    bucket = os.environ.get("SUPABASE_BUCKET", "").strip() or "po-files"
    if not url or not key:
        logger.error("Storage is not configured: set SUPABASE_URL and SUPABASE_SECRET_KEY")
        raise HTTPException(503, "File storage is not available right now.")
    return url + "/storage/v1", key, bucket


def _key_kind(key: str) -> str:
    """Which sort of key is configured. Never returns any part of the value."""
    if key.startswith("sb_secret_"):
        return "secret"
    if key.startswith("sb_publishable_"):
        return "publishable (wrong key, use the secret key)"
    return "legacy JWT" if key.startswith("eyJ") else "unrecognised"


def _safe_reason(response: httpx.Response, key: str) -> str:
    """Storage's own error text, with anything that looks like a key removed."""
    try:
        body = response.json()
        text = f"{body.get('error')}: {body.get('message')}"
    except (ValueError, AttributeError):
        return "no readable reason"
    text = text.replace(key, "***")
    text = re.sub(r"(sb_[a-z]+_|eyJ|token=)\S*", "***", text)
    return " ".join(text.split())[:200]


def _post(url: str, key: str, **kwargs) -> httpx.Response:
    # Storage requires both headers. For an sb_secret_ key, which is not a JWT,
    # Supabase accepts Authorization only when it exactly matches apikey.
    headers = {
        "apikey": key,
        "Authorization": f"Bearer {key}",
        **kwargs.pop("headers", {}),
    }
    try:
        response = httpx.post(url, headers=headers, timeout=15, **kwargs)
    except Exception as exc:
        # Only the error type is logged, so a bad key value cannot reach the logs.
        logger.error("Storage request failed: %s", type(exc).__name__)
        raise HTTPException(502, "File storage did not respond. Try again.") from None
    if response.status_code >= 300:
        logger.error(
            "Storage request failed: HTTP %s, %s (key type: %s)",
            response.status_code,
            _safe_reason(response, key),
            _key_kind(key),
        )
        raise HTTPException(502, "File storage rejected the request. Try again.")
    return response


def upload_pdf(file_key: str, data: bytes) -> None:
    base, key, bucket = _settings()
    _post(
        f"{base}/object/{bucket}/{file_key}",
        key,
        content=data,
        headers={"Content-Type": "application/pdf"},
    )


def signed_link(file_key: str) -> str:
    base, key, bucket = _settings()
    response = _post(
        f"{base}/object/sign/{bucket}/{file_key}",
        key,
        json={"expiresIn": LINK_SECONDS},
    )
    try:
        path = response.json()["signedURL"]
    except (ValueError, KeyError, TypeError):
        logger.error("Storage returned no signed link")
        raise HTTPException(502, "File storage rejected the request. Try again.") from None
    return base + path

import os
import secrets
import threading

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

hasher = PasswordHasher()


def hash_password(password: str) -> str:
    return hasher.hash(password)


# Each Argon2 check uses about 64 MiB, so only two may run at once.
# This limits memory use. It does not stop password guessing.
HASH_SLOTS = threading.BoundedSemaphore(2)


class LoginBusy(Exception):
    pass


def verify_password(password_hash: str, password: str) -> bool:
    if not HASH_SLOTS.acquire(timeout=5):
        raise LoginBusy
    try:
        return hasher.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False
    finally:
        HASH_SLOTS.release()


def get_session_secret() -> str:
    """The key that signs the session cookie. It comes from the environment only."""
    value = os.environ.get("SESSION_SECRET", "")
    if len(value) < 32:
        raise RuntimeError("SESSION_SECRET must be set to at least 32 characters")
    return value


def cookie_secure() -> bool:
    """HTTPS-only cookie unless COOKIE_SECURE=false (for http://localhost)."""
    return os.environ.get("COOKIE_SECURE", "true").lower() != "false"


def new_token() -> str:
    return secrets.token_urlsafe(32)


def tokens_match(expected: str | None, received: object) -> bool:
    if not expected or not isinstance(received, str):
        return False
    return secrets.compare_digest(expected.encode(), received.encode())


# Used when a username does not exist, so both login failures do similar work.
DUMMY_HASH = hasher.hash(new_token())

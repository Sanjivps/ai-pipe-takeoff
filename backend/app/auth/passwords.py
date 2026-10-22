"""Password hashing (Argon2id via argon2-cffi), the password rule and temporary passwords."""
from __future__ import annotations

import secrets

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

MIN_LENGTH = 8
MAX_LENGTH = 256

_hasher = PasswordHasher()  # Argon2id, library defaults (RFC 9106 "low memory" profile)
#: Verified against when the email is unknown, so a miss costs as long as a wrong password.
_DUMMY_HASH = _hasher.hash(secrets.token_urlsafe(16))

# Easy to read aloud or type from a note: no 0/O, 1/l/I.
_TEMP_ALPHABET = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str | None, password: str) -> bool:
    """True when ``password`` matches. Constant-time (Argon2 compares digests in constant time);
    a missing hash still runs one verification so timing doesn't reveal whether the account exists."""
    try:
        return _hasher.verify(password_hash or _DUMMY_HASH, password) and password_hash is not None
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def needs_rehash(password_hash: str) -> bool:
    try:
        return _hasher.check_needs_rehash(password_hash)
    except InvalidHashError:
        return True


def password_problem(password: str, *, email: str = "", name: str = "") -> str | None:
    """Why ``password`` is not acceptable, or None. Deliberately simple (NIST 800-63B style):
    a minimum length and no obvious copies of the account's own details."""
    if len(password) < MIN_LENGTH:
        return f"Use at least {MIN_LENGTH} characters."
    if len(password) > MAX_LENGTH:
        return f"Use at most {MAX_LENGTH} characters."
    if not password.strip():
        return "The password can’t be only spaces."
    lowered = password.lower()
    if email and lowered in {email.lower(), email.lower().split("@")[0]}:
        return "Don’t use your email address as the password."
    if name and lowered == name.strip().lower():
        return "Don’t use your name as the password."
    if lowered in {"password", "password1", "12345678", "123456789", "1234567890", "qwertyuiop", "estimator"}:
        return "That password is too easy to guess."
    return None


def temporary_password(length: int = 14) -> str:
    return "".join(secrets.choice(_TEMP_ALPHABET) for _ in range(length))

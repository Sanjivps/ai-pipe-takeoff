"""Password hashing (Argon2id via argon2-cffi), the password rule and temporary passwords.

The rule (NIST SP 800-63B style: length and a block list, no composition rules or expiry):

* at least ``PASSWORD_MIN_LENGTH`` characters (12 by default, ``app.config``), at most 256;
* not a common or breached password, checked offline against ``data/common_passwords.txt.gz``
  (the 30,000 most common passwords of the zxcvbn frequency lists, MIT licence; see
  THIRD_PARTY_LICENSES.md), also with numbers or symbols added before or after and with the usual
  letter swaps (``P@ssw0rd2024!``);
* not a keyboard or alphabet run (``qwertyuiopas``, ``123456789012``) or one short chunk repeated;
* not the account's own email, name or one of ``PASSWORD_BLOCKED_WORDS`` (the company's name,
  say), alone or with numbers or symbols added.
"""
from __future__ import annotations

import gzip
import re
import secrets
from functools import lru_cache
from pathlib import Path

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from app.config import get_settings

#: The default minimum; the install's own is ``Settings.PASSWORD_MIN_LENGTH``.
MIN_LENGTH = 12
#: The lowest minimum an install may configure.
MIN_LENGTH_FLOOR = 8
MAX_LENGTH = 256

COMMON_LIST = Path(__file__).with_name("data") / "common_passwords.txt.gz"

_hasher = PasswordHasher()  # Argon2id, library defaults (RFC 9106 "low memory" profile)
#: Verified against when the email is unknown, so a miss costs as long as a wrong password.
_DUMMY_HASH = _hasher.hash(secrets.token_urlsafe(16))

# Easy to read aloud or type from a note: no 0/O, 1/l/I.
_TEMP_ALPHABET = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"

TOO_COMMON = "That password is too common: it appears on lists of leaked passwords. Choose something less predictable."
TOO_PREDICTABLE = "That password is too easy to guess (a keyboard or alphabet run, or a repeated pattern)."
#: Always blocked, whatever the list says (the product's own name).
_BUILT_IN_WORDS = frozenset({"estimator", "takeoff"})

# Common letter swaps, undone before the list check ("p@ssw0rd" -> "password").
_LEET = str.maketrans({"0": "o", "1": "i", "!": "i", "3": "e", "4": "a", "@": "a", "5": "s", "$": "s", "7": "t", "8": "b"})
# Numbers, punctuation and spaces people add before or after a word.
_PADDING = re.compile(r"^[\W\d_]*(.*?)[\W\d_]*$", re.S)
_RUNS = (
    "abcdefghijklmnopqrstuvwxyz",
    "0123456789",
    "qwertyuiopasdfghjklzxcvbnm",
    "1qaz2wsx3edc4rfv5tgb6yhn7ujm8ik9ol0p",
    "qazwsxedcrfvtgbyhnujmikolp",
    "1234567890",
)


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


@lru_cache(maxsize=1)
def common_passwords() -> frozenset[str]:
    """The bundled list, lower case (about 30,000 entries, ~2 MB in memory, read once)."""
    with gzip.open(COMMON_LIST, "rt", encoding="utf-8") as f:
        return frozenset(line.strip().lower() for line in f if line.strip())


def _is_run(text: str) -> bool:
    """A stretch of one keyboard row or column, or the alphabet or digits, either way round."""
    if len(text) < 4:
        return False
    for run in _RUNS:
        looped = run * (len(text) // len(run) + 2)
        if text in looped or text in looped[::-1]:
            return True
    return False


def _is_repeat(text: str) -> bool:
    """One chunk repeated three or more times (``aaaaaaaaaaaa``, ``abcabcabcabc``, ``passpasspass``)."""
    n = len(text)
    return any(n % k == 0 and text == text[:k] * (n // k) for k in range(1, n // 3 + 1))


def _core(text: str) -> str:
    """``text`` without the numbers, punctuation and spaces around it."""
    m = _PADDING.match(text)
    return m.group(1) if m else text


def _squash(text: str) -> str:
    return re.sub(r"[\W_]+", "", text)


def password_problem(
    password: str,
    *,
    email: str = "",
    name: str = "",
    min_length: int = MIN_LENGTH,
    check_common: bool = True,
    blocked_words: tuple[str, ...] = (),
) -> str | None:
    """Why ``password`` is not acceptable, or None."""
    min_length = max(MIN_LENGTH_FLOOR, int(min_length))
    if len(password) < min_length:
        return f"Use at least {min_length} characters."
    if len(password) > MAX_LENGTH:
        return f"Use at most {MAX_LENGTH} characters."
    if not password.strip():
        return "The password can’t be only spaces."
    lowered = password.lower()
    squashed = _squash(lowered)
    variants = {lowered, squashed, _core(lowered), lowered.translate(_LEET), _core(lowered.translate(_LEET)),
                _squash(_core(lowered))}
    variants.discard("")

    local = email.lower().split("@")[0] if email else ""
    own = {w for w in (email.lower(), local, _squash(local), name.strip().lower(), _squash(name.lower())) if len(w) >= 3}
    if own & variants:
        return "Don’t use your name or email address as the password."
    words = {_squash(w.lower()) for w in (*blocked_words, *_BUILT_IN_WORDS)} - {""}
    if words & {_squash(v) for v in variants}:
        return "That password is too easy to guess: don’t use the company’s or the product’s name."
    if _is_repeat(squashed or lowered) or _is_run(squashed or lowered):
        return TOO_PREDICTABLE
    if check_common:
        common = common_passwords()
        # Only padding removed ("sunshine2024!"), or the whole password: a core of 4+ characters.
        if any(v in common for v in variants if len(v) >= 4 or v == lowered):
            return TOO_COMMON
    return None


#: Shortest generated temporary password (longer when the install's minimum is higher).
TEMP_LENGTH = 16


def temporary_password(length: int | None = None) -> str:
    """A random password from an easy-to-read alphabet, at least ``TEMP_LENGTH`` characters and
    never shorter than the install's ``PASSWORD_MIN_LENGTH``, so it always passes the rule."""
    if length is None:
        length = max(TEMP_LENGTH, get_settings().PASSWORD_MIN_LENGTH)
    length = min(max(int(length), MIN_LENGTH_FLOOR), MAX_LENGTH)
    while True:
        candidate = "".join(secrets.choice(_TEMP_ALPHABET) for _ in range(length))
        # A random string of this length is practically never a run or a repeat; checked anyway.
        if not (_is_run(candidate.lower()) or _is_repeat(candidate.lower())):
            return candidate

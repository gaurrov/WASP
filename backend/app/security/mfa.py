"""RFC 6238 TOTP Multi-Factor Authentication (zero external dependencies).

Provides:
- Cryptographically random Base32 secret generation (160-bit)
- RFC 6238 / RFC 4226 TOTP generation and constant-time verification with +/-1 step skew window
- Standard `otpauth://totp/...` provisioning URI for Authenticator apps (Google/Microsoft/Authy)
- Single-use SHA-256 hashed backup recovery codes
"""

import base64
import hashlib
import hmac
import secrets
import struct
import time
from urllib.parse import quote

TOTP_PERIOD = 30
TOTP_DIGITS = 6
TOTP_SKEW_STEPS = 1


def generate_totp_secret(num_bytes: int = 20) -> str:
    """Generate a 160-bit Base32-encoded TOTP secret (without padding)."""
    return base64.b32encode(secrets.token_bytes(num_bytes)).decode("ascii").rstrip("=")


def _normalize_b32(secret: str) -> bytes:
    cleaned = secret.strip().replace(" ", "").upper()
    pad = (-len(cleaned)) % 8
    return base64.b32decode(cleaned + ("=" * pad), casefold=True)


def totp_at(secret: str, timestamp: int | None = None, *, period: int = TOTP_PERIOD) -> str:
    """Compute the 6-digit RFC 6238 TOTP code for a given Unix timestamp."""
    ts = int(time.time()) if timestamp is None else int(timestamp)
    counter = ts // period
    key = _normalize_b32(secret)
    msg = struct.pack(">Q", counter)
    digest = hmac.new(key, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    raw_int = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    code_int = raw_int % (10**TOTP_DIGITS)
    return f"{code_int:0{TOTP_DIGITS}d}"


def verify_totp(
    secret: str,
    code: str,
    *,
    timestamp: int | None = None,
    skew: int = TOTP_SKEW_STEPS,
) -> bool:
    """Verify a TOTP code within [-skew, +skew] 30-second windows using constant-time comparison."""
    cleaned = code.strip().replace(" ", "").replace("-", "")
    if len(cleaned) != TOTP_DIGITS or not cleaned.isdigit():
        return False
    now = int(time.time()) if timestamp is None else int(timestamp)
    for delta in range(-skew, skew + 1):
        expected = totp_at(secret, now + delta * TOTP_PERIOD)
        if hmac.compare_digest(cleaned, expected):
            return True
    return False


def provisioning_uri(secret: str, email: str, issuer: str = "WASP") -> str:
    """Build an otpauth://totp URI compatible with Google Authenticator, Authy, and 1Password."""
    label = quote(f"{issuer}:{email}")
    return f"otpauth://totp/{label}?secret={secret}&issuer={quote(issuer)}&algorithm=SHA1&digits={TOTP_DIGITS}&period={TOTP_PERIOD}"


def generate_backup_codes(count: int = 8) -> tuple[list[str], list[str]]:
    """Return (plaintext_codes_to_show_once, sha256_hashes_to_store)."""
    plain: list[str] = []
    hashed: list[str] = []
    for _ in range(count):
        raw = f"{secrets.token_hex(2).upper()}-{secrets.token_hex(2).upper()}"
        plain.append(raw)
        hashed.append(hash_backup_code(raw))
    return plain, hashed


def hash_backup_code(code: str) -> str:
    normalized = code.strip().upper().replace(" ", "")
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def consume_backup_code(code: str, stored_hashes: list[str] | None) -> tuple[bool, list[str]]:
    """Verify and consume a single-use backup code. Returns (matched, remaining_hashes)."""
    if not stored_hashes:
        return False, []
    candidate = hash_backup_code(code)
    for idx, h in enumerate(stored_hashes):
        if hmac.compare_digest(candidate, h):
            remaining = stored_hashes[:idx] + stored_hashes[idx + 1 :]
            return True, remaining
    return False, list(stored_hashes)

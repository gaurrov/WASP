"""Native Rust security primitives (`wasp_sec_core`) with O(n) Python fallback."""

from __future__ import annotations

import hashlib
import re

try:
    import wasp_sec_core as _native

    USING_RUST_NATIVE = True
except ImportError:
    _native = None
    USING_RUST_NATIVE = False

_SECRET_RE = re.compile(r"\b(?:AIza|gsk_|sk-)[A-Za-z0-9_\-]{12,}\b")
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")
_PAN_RE = re.compile(r"\b[A-Z]{5}[0-9]{4}[A-Z]\b")
_PHONE_AADHAAR_RE = re.compile(r"(?<!\w)(?:\+?\d[\d\-]{9,13}\d)(?!\w)")


def scrub_pii(text: str) -> str:
    """Redact emails, PANs, phone/Aadhaar numbers, and API keys before LLM egress."""
    if _native is not None:
        return _native.scrub_pii(text)
    out = _SECRET_RE.sub("[REDACTED_SECRET]", text)
    out = _EMAIL_RE.sub("[REDACTED_EMAIL]", out)
    out = _PAN_RE.sub("[REDACTED_PAN]", out)
    out = _PHONE_AADHAAR_RE.sub("[REDACTED_ID]", out)
    return out


def sha256_hex(data: bytes) -> str:
    """Compute lowercase SHA-256 hex digest."""
    if _native is not None:
        return _native.sha256_hex(data)
    return hashlib.sha256(data).hexdigest()


def verify_magic_bytes(data: bytes) -> str | None:
    """Return allowed MIME type from raw file magic bytes, or None if disallowed."""
    if _native is not None:
        return _native.verify_magic_bytes(data)
    if data.startswith(b"%PDF-"):
        return "application/pdf"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith((b"II*\x00", b"MM\x00*")):
        return "image/tiff"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None

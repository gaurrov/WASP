from app.security.native import scrub_pii, sha256_hex, verify_magic_bytes


def test_scrub_pii_redacts_sensitive_tokens():
    raw = (
        "Dean email dean@college.edu, PAN ABCDE1234F, "
        "phone +91-9876543210, key AIzaSyD1234567890abcdef"
    )
    scrubbed = scrub_pii(raw)
    assert "[REDACTED_EMAIL]" in scrubbed
    assert "[REDACTED_PAN]" in scrubbed
    assert "[REDACTED_ID]" in scrubbed
    assert "[REDACTED_SECRET]" in scrubbed
    assert "dean@college.edu" not in scrubbed
    assert "ABCDE1234F" not in scrubbed
    assert "AIzaSyD1234567890abcdef" not in scrubbed


def test_sha256_hex_and_magic_bytes():
    digest = sha256_hex(b"wasp")
    assert len(digest) == 64
    assert verify_magic_bytes(b"%PDF-1.7\n") == "application/pdf"
    assert verify_magic_bytes(b"\x89PNG\r\n\x1a\n") == "image/png"
    assert verify_magic_bytes(b"MZ\x90\x00") is None

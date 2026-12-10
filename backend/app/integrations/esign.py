"""eSign mock: an HMAC over the payload hash with a public demo key. Not a legal signature."""

import hashlib
import hmac

DEMO_KEY = b"wasp-mock-esign-not-a-secret"


def sign(payload_sha256: str, signer: str) -> dict:
    signature = hmac.new(DEMO_KEY, payload_sha256.encode(), hashlib.sha256).hexdigest()
    return {
        "mock": True,
        "signature": signature,
        "certificate": {
            "subject": f"MOCK eSign - {signer} - not legally valid",
            "serial": signature[:16],
            "issuer": "WASP mock CA",
        },
    }

"""Payments mock: a deterministic charge reference. Labelled mock; no gateway is reached."""

import hashlib


def charge(case_id: str, key: str, amount_paise: int) -> dict:
    digest = hashlib.sha256(f"{case_id}:{key}".encode()).hexdigest()
    return {
        "mock": True,
        "reference": "MOCKPAY-" + digest[:12].upper(),
        "amount_paise": amount_paise,
    }

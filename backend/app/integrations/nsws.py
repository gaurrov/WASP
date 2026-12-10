"""NSWS mock: a project lookup and a status push. Labelled mock; no real NSWS access."""

import hashlib


def lookup(nsws_id: str) -> dict:
    sha = hashlib.sha256(nsws_id.encode()).hexdigest()
    return {"mock": True, "nsws_id": nsws_id, "project": f"MOCK project {sha[:6]}"}


def push_status(nsws_id: str, status: str, case_ref: str) -> dict:
    sha = hashlib.sha256(f"{nsws_id}|{status}|{case_ref}".encode()).hexdigest()
    return {"mock": True, "ack": f"MOCK-ACK-{sha[:10]}"}

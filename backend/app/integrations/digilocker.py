"""DigiLocker mock: `digilocker://mock/<issuer>/<doc>` returns a synthetic PDF. Labelled mock."""

import re
from datetime import date

from app import synthetic
from app.integrations import IntegrationError

# Fixed date so the bytes never change between runs; the NOC is valid through December 2026.
DOCS = {
    "fire_noc": lambda: synthetic.fire_noc(date(2026, 12, 1))[0],
    "land_document": lambda: synthetic.land_document()[0],
}
URI = re.compile(r"digilocker://mock/([a-z0-9-]{2,40})/(fire_noc|land_document)")


def fetch(uri: str) -> dict:
    match = URI.fullmatch(uri)
    if match is None:
        raise IntegrationError(
            "Unknown DigiLocker (mock) document. Try digilocker://mock/tnfrs/fire_noc"
        )
    issuer, doc = match.groups()
    return {"mock": True, "issuer": issuer, "doc": doc, "data": DOCS[doc]()}

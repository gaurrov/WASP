"""Document Extraction & Discrepancy Agent."""

import io
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.agents.llm import generate_text
from app.config import get_settings


def authenticity_weights() -> Path:
    return Path(get_settings().model_cache_dir) / "doc_authenticity.pt"


@lru_cache(maxsize=1)
def _load_authenticity_model():
    weights = authenticity_weights()
    if not weights.exists():
        return None
    import torch

    from app.agents.train_authenticity import AuthenticityCNN

    device = "cuda" if torch.cuda.is_available() else "cpu"
    model = AuthenticityCNN().to(device)
    model.load_state_dict(torch.load(weights, map_location=device, weights_only=True))
    model.eval()
    return model, device


def check_document_authenticity(image_bytes: bytes) -> dict[str, Any]:
    """Scan an ingested document image/page and classify it as original or fake."""
    loaded = _load_authenticity_model()
    if loaded is None:
        return {"label": "unknown", "confidence": 0.0}
    import torch
    from PIL import Image

    from app.agents.train_authenticity import image_to_tensor

    model, device = loaded
    img = Image.open(io.BytesIO(image_bytes)).convert("RGB")
    x = image_to_tensor(img).unsqueeze(0).to(device)
    with torch.no_grad():
        probs = torch.softmax(model(x), dim=1)[0]
    pred = int(probs.argmax().item())
    return {
        "label": "fake" if pred == 1 else "original",
        "confidence": round(float(probs[pred].item()), 4),
    }


def analyze_low_confidence_fields(flagged_fields: list[dict[str, Any]]) -> str:
    """Summarize low-confidence OCR readings and suggest targeted reviewer checks."""
    if not flagged_fields:
        return "All extracted document fields met the confidence threshold."

    lines = [
        f"- {f.get('field_name', 'unknown')} = '{f.get('value', '')}' "
        f"(page {f.get('page', '?')}, confidence {f.get('confidence', 0):.2f})"
        for f in flagged_fields[:15]
    ]
    fallback = "Flagged low-confidence readings for human verification:\n" + "\n".join(lines)

    return generate_text(
        system_prompt=(
            "You are an AICTE document scrutiny assistant. Summarize the uncertain OCR readings "
            "concisely and tell the reviewer which exact pages/fields to verify."
        ),
        user_prompt="Uncertain extracted fields:\n" + "\n".join(lines),
        fallback=fallback,
        task="field_review",
    )

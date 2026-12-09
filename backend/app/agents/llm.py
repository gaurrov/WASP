"""Optional in-process local LLM (Hugging Face transformers; no Ollama or network service).

Disabled by default. When disabled, or when torch/transformers or the model are missing, every
caller gets its deterministic fallback text instead.
"""

import logging
from functools import lru_cache
from pathlib import Path

from app.config import get_settings

logger = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def _load_pipeline():
    settings = get_settings()
    if not settings.llm_enabled or not settings.llm_model_id:
        return None
    try:
        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer

        is_local = Path(settings.llm_model_id).exists()
        device = "cuda" if torch.cuda.is_available() else "cpu"
        dtype = torch.bfloat16 if device == "cuda" else torch.float16
        tokenizer = AutoTokenizer.from_pretrained(settings.llm_model_id, local_files_only=is_local)
        model = AutoModelForCausalLM.from_pretrained(
            settings.llm_model_id,
            dtype=dtype,
            low_cpu_mem_usage=True,
            device_map={"": 0} if device == "cuda" else None,
            local_files_only=is_local,
        )
        if device == "cpu":
            model.to("cpu")
        return tokenizer, model, device
    except Exception as exc:
        logger.warning(
            "Local LLM (%s) unavailable, using deterministic fallback: %s",
            settings.llm_model_id,
            exc,
        )
        return None


def generate_text(system_prompt: str, user_prompt: str, fallback: str) -> str:
    """Generate a response with the local LLM, or return fallback if it is unavailable."""
    loaded = _load_pipeline()
    if loaded is None:
        return fallback
    tokenizer, model, device = loaded
    try:
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]
        text = tokenizer.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
        inputs = tokenizer([text], return_tensors="pt").to(device)
        outputs = model.generate(
            **inputs,
            max_new_tokens=get_settings().llm_max_new_tokens,
            do_sample=False,
        )
        generated_ids = outputs[0][inputs["input_ids"].shape[1] :]
        return tokenizer.decode(generated_ids, skip_special_tokens=True).strip() or fallback
    except Exception as exc:
        logger.warning("Local LLM generation failed, using fallback: %s", exc)
        return fallback

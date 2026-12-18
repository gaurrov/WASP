"""Advisory text generation with cost-aware model routing.

Order of attempts for one request:
1. Cloud models for the task's tier (Gemini, then Groq by default), skipping any provider without
   an API key. A light task uses cheap, fast models; only a heavy task pays for the larger ones.
2. The optional in-process local model (Hugging Face transformers), if enabled.
3. The caller's deterministic fallback text.

Every result is advisory: nothing here changes a finding or a status. Prompts and keys are never
logged; each cloud call logs only provider, model, tier, token counts and latency for cost review.
"""

import logging
import sys
import time
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Literal

import httpx

from app.config import get_settings
from app.security.native import scrub_pii, sha256_hex

logger = logging.getLogger(__name__)

Tier = Literal["light", "heavy"]
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"


@dataclass(frozen=True)
class Choice:
    provider: str  # "gemini" | "groq"
    model: str


def complexity(task: str, user_prompt: str) -> Tier:
    """Heavy only when the work needs it: a reviewer brief over many findings, or a long prompt.
    Everything else (short drafts, few items) goes to the cheap tier."""
    s = get_settings()
    items = sum(1 for line in user_prompt.splitlines() if line.lstrip().startswith("- "))
    if len(user_prompt) >= s.llm_heavy_min_chars:
        return "heavy"
    if task in s.llm_heavy_tasks and items >= s.llm_heavy_min_items:
        return "heavy"
    return "light"


def parse_models(spec: str) -> list[Choice]:
    """Parse "gemini:model-a,groq:model-b" into ordered choices, skipping malformed entries."""
    out = []
    for part in spec.split(","):
        provider, _, model = part.strip().partition(":")
        if provider in PROVIDERS and model:
            out.append(Choice(provider, model))
    return out


def candidates(tier: Tier) -> list[Choice]:
    s = get_settings()
    keys = {"gemini": s.gemini_api_key, "groq": s.groq_api_key}
    spec = s.llm_heavy_models if tier == "heavy" else s.llm_light_models
    return [c for c in parse_models(spec) if keys[c.provider]]


def _gemini(c: Choice, system: str, user: str, max_tokens: int) -> tuple[str, dict]:
    s = get_settings()
    r = httpx.post(
        GEMINI_URL.format(model=c.model),
        headers={"x-goog-api-key": s.gemini_api_key},  # header, never the URL, so it isn't logged
        json={
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": {"maxOutputTokens": max_tokens, "temperature": 0.2},
        },
        timeout=s.llm_timeout_seconds,
    )
    r.raise_for_status()
    body = r.json()
    parts = (body.get("candidates") or [{}])[0].get("content", {}).get("parts", [])
    usage = body.get("usageMetadata", {})
    return "".join(p.get("text", "") for p in parts).strip(), {
        "in": usage.get("promptTokenCount"),
        "out": usage.get("candidatesTokenCount"),
    }


def _groq(c: Choice, system: str, user: str, max_tokens: int) -> tuple[str, dict]:
    s = get_settings()
    r = httpx.post(
        GROQ_URL,
        headers={"Authorization": f"Bearer {s.groq_api_key}"},
        json={
            "model": c.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "max_tokens": max_tokens,
            "temperature": 0.2,
        },
        timeout=s.llm_timeout_seconds,
    )
    r.raise_for_status()
    body = r.json()
    usage = body.get("usage", {})
    text = (body.get("choices") or [{}])[0].get("message", {}).get("content") or ""
    return text.strip(), {"in": usage.get("prompt_tokens"), "out": usage.get("completion_tokens")}


PROVIDERS = {"gemini": _gemini, "groq": _groq}


def _cloud(tier: Tier, system: str, user: str) -> str | None:
    s = get_settings()
    # Thinking models spend part of the output budget reasoning, so the heavy tier gets more room.
    max_tokens = s.llm_heavy_max_tokens if tier == "heavy" else s.llm_light_max_tokens
    for c in candidates(tier):
        started = time.monotonic()
        try:
            text, usage = PROVIDERS[c.provider](c, system, user, max_tokens)
        except Exception as exc:  # timeouts, HTTP errors, malformed bodies: try the next model
            status = getattr(getattr(exc, "response", None), "status_code", "")
            logger.warning(
                "LLM %s/%s (%s) failed: %s %s",
                c.provider,
                c.model,
                tier,
                type(exc).__name__,
                status,
            )
            continue
        if text:
            logger.info(
                "LLM %s/%s tier=%s tokens_in=%s tokens_out=%s ms=%d",
                c.provider,
                c.model,
                tier,
                usage.get("in"),
                usage.get("out"),
                (time.monotonic() - started) * 1000,
            )
            return text
        logger.warning("LLM %s/%s (%s) returned no text", c.provider, c.model, tier)
    return None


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


def _local(system_prompt: str, user_prompt: str) -> str | None:
    loaded = _load_pipeline()
    if loaded is None:
        return None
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
        return tokenizer.decode(generated_ids, skip_special_tokens=True).strip() or None
    except Exception as exc:
        logger.warning("Local LLM generation failed, using fallback: %s", exc)
        return None


# Successful cloud answers by exact prompt: regenerating an unchanged brief costs nothing.
# shortcut: per-process and unbounded in time; move to Redis with a TTL if answers must refresh.
_answers: dict[tuple[str, str, str], str] = {}
CACHE_SIZE = 256


@lru_cache(maxsize=1)
def _load_polarflash():
    """Load local Gemma4-2B from F:\\POLAR-FLASH (.pflash) as a failsafe to cloud APIs."""
    settings = get_settings()
    if not settings.polarflash_enabled:
        return None
    model_path = Path(settings.polarflash_model_path)
    if not model_path.exists():
        logger.warning("PolarFlash Gemma4-2B model not found at %s", model_path)
        return None
    pkg_dir = Path(settings.polarflash_package_dir)
    if pkg_dir.exists() and str(pkg_dir) not in sys.path:
        sys.path.insert(0, str(pkg_dir))
    try:
        from polarflash import AutoEngine, PFlashReader  # type: ignore[import-not-found]

        reader = PFlashReader(str(model_path))
        engine = AutoEngine(reader) if callable(AutoEngine) else AutoEngine()
        logger.info("Loaded local PolarFlash Gemma4-2B failsafe from %s", model_path)
        return ("polarflash", engine, reader)
    except Exception as exc:
        logger.warning(
            "PolarFlash runtime unavailable for %s (%s); trying HF local fallback",
            model_path,
            exc,
        )
        return None


def _polarflash_local(system_prompt: str, user_prompt: str) -> str | None:
    loaded = _load_polarflash()
    if loaded is None:
        return None
    _, engine, _reader = loaded
    prompt = (
        f"<start_of_turn>system\n{system_prompt}<end_of_turn>\n"
        f"<start_of_turn>user\n{user_prompt}<end_of_turn>\n"
        "<start_of_turn>model\n"
    )
    started = time.monotonic()
    try:
        max_tokens = get_settings().llm_max_new_tokens
        if hasattr(engine, "generate"):
            out = engine.generate(prompt, max_new_tokens=max_tokens)
        elif hasattr(engine, "infer"):
            out = engine.infer(prompt, max_new_tokens=max_tokens)
        else:
            return None
        text = str(out).strip()
        if text:
            logger.info(
                "LLM polarflash/gemma-4-E2B failsafe ms=%d",
                (time.monotonic() - started) * 1000,
            )
            return text
    except Exception as exc:
        logger.warning("PolarFlash Gemma4-2B generation failed: %s", exc)
    return None


def generate_text(
    system_prompt: str, user_prompt: str, fallback: str, task: str = "general"
) -> str:
    """Cloud model for the task's tier, else PolarFlash Gemma4-2B, else HF local, else fallback."""
    safe_prompt = scrub_pii(user_prompt)
    tier = complexity(task, safe_prompt)
    key = sha256_hex(f"{tier}\x00{system_prompt}\x00{safe_prompt}".encode())
    if key in _answers:
        return _answers[key]
    text = _cloud(tier, system_prompt, safe_prompt)
    if text:
        if len(_answers) >= CACHE_SIZE:
            _answers.pop(next(iter(_answers)))  # drop the oldest
        _answers[key] = text
        return text
    return (
        _polarflash_local(system_prompt, safe_prompt)
        or _local(system_prompt, safe_prompt)
        or fallback
    )

"""Cost-aware model routing. httpx is stubbed: tests never reach a provider or need a key."""

import httpx
import pytest

from app.agents import llm
from app.agents.compliance_agent import draft_clarification_notice, summarize_case_findings
from app.config import get_settings


class Reply:
    def __init__(self, body: dict, status: int = 200):
        self.body, self.status_code = body, status

    def raise_for_status(self):
        if self.status_code >= 400:
            raise httpx.HTTPStatusError("boom", request=None, response=self)  # type: ignore[arg-type]

    def json(self):
        return self.body


def gemini_ok(text: str) -> Reply:
    return Reply(
        {
            "candidates": [{"content": {"parts": [{"text": text}]}}],
            "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 5},
        }
    )


def groq_ok(text: str) -> Reply:
    return Reply(
        {
            "choices": [{"message": {"content": text}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5},
        }
    )


@pytest.fixture
def calls(monkeypatch):
    """Record every provider call; the test sets `calls.replies` to script the answers."""

    class Recorder(list):
        replies: list = []

    rec = Recorder()

    def post(url, headers=None, json=None, timeout=None):
        rec.append({"url": url, "headers": headers, "json": json})
        reply = rec.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(llm.httpx, "post", post)
    monkeypatch.setattr(get_settings(), "llm_enabled", False)
    llm._answers.clear()
    return rec


@pytest.fixture
def keys(monkeypatch):
    monkeypatch.setattr(get_settings(), "gemini_api_key", "g-key")
    monkeypatch.setattr(get_settings(), "groq_api_key", "q-key")


def items(n: int) -> str:
    return "Findings:\n" + "\n".join(f"- [R{i}] Check {i}: detail" for i in range(n))


def test_only_big_briefs_and_long_prompts_are_heavy():
    assert llm.complexity("clarification_notice", items(3)) == "light"
    assert llm.complexity("reviewer_brief", items(5)) == "light"
    assert llm.complexity("reviewer_brief", items(6)) == "heavy"
    # Many items in a task that doesn't need reasoning stays cheap...
    assert llm.complexity("clarification_notice", items(10)) == "light"
    # ...unless the prompt itself is long.
    assert llm.complexity("clarification_notice", "x" * 2000) == "heavy"


def test_model_lists_skip_bad_entries_and_providers_without_keys(monkeypatch):
    assert llm.parse_models("gemini:a, groq:b,openai:c,gemini:,junk") == [
        llm.Choice("gemini", "a"),
        llm.Choice("groq", "b"),
    ]
    monkeypatch.setattr(get_settings(), "gemini_api_key", "")
    monkeypatch.setattr(get_settings(), "groq_api_key", "q-key")
    assert [c.provider for c in llm.candidates("light")] == ["groq"]


def test_no_keys_means_no_network_and_the_fallback(calls, monkeypatch):
    monkeypatch.setattr(get_settings(), "gemini_api_key", "")
    monkeypatch.setattr(get_settings(), "groq_api_key", "")
    assert llm.generate_text("sys", items(2), fallback="FALLBACK") == "FALLBACK"
    assert calls == []


def test_a_light_task_uses_the_cheap_model_first(calls, keys):
    calls.replies = [gemini_ok("brief")]
    assert llm.generate_text("sys", items(2), "FALLBACK", task="clarification_notice") == "brief"
    (call,) = calls
    assert "gemini-2.5-flash-lite" in call["url"]
    # The key travels in a header, never in the URL where logs would keep it.
    assert "g-key" not in call["url"] and call["headers"] == {"x-goog-api-key": "g-key"}
    assert call["json"]["generationConfig"]["maxOutputTokens"] == 400


def test_a_heavy_task_uses_the_larger_model(calls, keys):
    calls.replies = [gemini_ok("deep brief")]
    assert llm.generate_text("sys", items(8), "FALLBACK", task="reviewer_brief") == "deep brief"
    assert "gemini-3-flash-preview" in calls[0]["url"]
    assert calls[0]["json"]["generationConfig"]["maxOutputTokens"] == 1500


def test_a_failing_or_empty_provider_falls_through_to_groq(calls, keys):
    calls.replies = [Reply({}, status=503), groq_ok("from groq")]
    assert llm.generate_text("sys", items(2), "FALLBACK") == "from groq"
    assert calls[1]["url"] == llm.GROQ_URL
    assert calls[1]["json"]["model"] == "openai/gpt-oss-20b"
    assert calls[1]["headers"] == {"Authorization": "Bearer q-key"}

    calls.clear()  # a new prompt, so the cached answer above doesn't apply
    calls.replies = [gemini_ok(""), httpx.ReadTimeout("slow")]
    assert llm.generate_text("sys", items(4), "FALLBACK") == "FALLBACK"
    assert len(calls) == 2


def test_the_agents_keep_their_deterministic_text_when_no_model_answers(calls, monkeypatch):
    monkeypatch.setattr(get_settings(), "gemini_api_key", "")
    monkeypatch.setattr(get_settings(), "groq_api_key", "")
    findings = [{"rule_id": "R1", "title": "Fire NOC", "detail": "expired", "status": "fail"}]
    assert "1 of 1 checks require attention" in summarize_case_findings(findings)
    assert draft_clarification_notice("ABC", findings).startswith("Dear ABC")


def test_an_unchanged_prompt_is_answered_once(calls, keys):
    calls.replies = [gemini_ok("brief")]
    first = llm.generate_text("sys", items(2), "FALLBACK", task="clarification_notice")
    again = llm.generate_text("sys", items(2), "FALLBACK", task="clarification_notice")
    assert first == again == "brief" and len(calls) == 1
    # A failure isn't cached, so the next request tries again.
    calls.replies = [Reply({}, status=500), Reply({}, status=500), gemini_ok("later")]
    assert llm.generate_text("sys", items(3), "FALLBACK") == "FALLBACK"
    assert llm.generate_text("sys", items(3), "FALLBACK") == "later"

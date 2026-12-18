from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="WASP_", extra="ignore")

    env: str = "dev"
    database_url: str = "postgresql+psycopg://wasp:wasp@localhost:15432/wasp"
    redis_url: str = "redis://localhost:6379/0"
    celery_eager: bool = False

    # "s3" (SeaweedFS in Docker Compose) or "local" (a directory, for running without Docker).
    storage_backend: str = "s3"
    local_storage_dir: str = "./data/documents"

    s3_endpoint: str = "http://localhost:8333"
    s3_access_key: str = "wasp"
    s3_secret_key: str = "wasp-secret"
    s3_bucket: str = "wasp-documents"

    jwt_secret: str = "dev-only-insecure-secret-change-me-0000"
    jwt_algorithm: str = "HS256"
    jwt_ttl_minutes: int = 60 * 8

    cors_origins: list[str] = ["http://localhost:5173"]

    # Extracted values below this confidence are flagged for human verification.
    low_confidence_threshold: float = 0.80

    # Monitoring (alerts). Day counts are deliberately simple policy knobs for the demo.
    monitoring_interval_seconds: int = 3600
    expiry_warning_days: int = 90  # certificate expiring within this → medium alert
    expiry_urgent_days: int = 30  # ... within this → high
    clarification_response_days: int = 15  # institution must respond within this
    review_sla_days: int = 7  # reviewer should act within this
    escalate_after_days: int = 7  # overdue this long → escalated
    evc_schedule_days: int = 10  # a committee stage's visit/hearing is scheduled within this
    evc_report_days: int = 7  # the visit report is due this long after the visit
    appeal_window_days: int = 30  # provisional, not an APH norm
    milestone_notice_days: int = 2  # alert the committee this many days before a milestone is due
    undertaking_notice_days: int = 14  # provisional reminder window, not an APH norm
    # Share of an alert's window used before it is a "warning" / "imminent". Provisional, not norms.
    alert_tier_warning: float = 0.5
    alert_tier_imminent: float = 0.8

    # Notifications (outbox). The dev mailbox is the default channel and needs nothing; setting
    # smtp_host switches the email channel to SMTP.
    notify_interval_seconds: int = 60  # how often beat delivers pending messages
    notify_backoff_seconds: int = 60  # first retry delay; doubles each attempt
    notify_backoff_cap_seconds: int = 3600
    notify_max_attempts: int = 5  # then the delivery is dead until an admin retries it
    notify_deliver_on_commit: bool = True  # enqueue delivery right after a commit that queued mail
    public_base_url: str = "http://localhost:5173"  # used in links inside emails
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = "wasp@localhost"
    smtp_starttls: bool = True

    # The public verification pages need no sign-in, so they are rate limited per client address.
    public_rate_limit_per_minute: int = 60
    # Proxy addresses whose X-Forwarded-For hops are trusted when naming the client.
    trusted_proxies: list[str] = []

    # Local ONNX embedding model (fastembed, no GPU/torch). Dimension must match the model.
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    embedding_dim: int = 384
    model_cache_dir: str = "/models"

    # Optional local in-process LLM for the reviewer brief (Hugging Face transformers; torch and
    # transformers are not in the default image). Off, or failing to load, means the brief is
    # built deterministically from the findings. llm_model_id is a local path or a hub id.
    llm_enabled: bool = False
    llm_model_id: str = ""
    llm_max_new_tokens: int = 220

    # Local Gemma4-2B via PolarFlash (F:\POLAR-FLASH) as automatic failsafe to cloud APIs.
    polarflash_enabled: bool = True
    polarflash_package_dir: str = "F:/POLAR-FLASH"
    polarflash_model_path: str = "F:/POLAR-FLASH/models/gemma-4-E2B/gemma-4-E2B_it.pflash"

    # Cloud models, tried before the local one. A provider with no key is skipped, so with no
    # keys at all nothing leaves the machine. Lists are "provider:model" in order of preference;
    # check the model ids against each provider's current list before relying on them.
    gemini_api_key: str = ""
    groq_api_key: str = ""
    # Defaults are free-tier models (rate-limited; Gemini's free tier may use prompts to improve
    # Google's products). A model id that no longer exists just fails over to the next entry.
    llm_light_models: str = "gemini:gemini-2.5-flash-lite,groq:openai/gpt-oss-20b"
    llm_heavy_models: str = (
        "gemini:gemini-3-flash-preview,groq:openai/gpt-oss-120b,gemini:gemini-2.5-flash-lite"
    )
    # Cost routing: a task is heavy only past these sizes; everything else uses the light tier.
    llm_heavy_tasks: list[str] = ["reviewer_brief"]
    llm_heavy_min_items: int = 6
    llm_heavy_min_chars: int = 2000
    llm_light_max_tokens: int = 400
    llm_heavy_max_tokens: int = 1500
    llm_timeout_seconds: float = 20

    # Government integrations. "mock" is offline and deterministic. "sandbox" and "production" have
    # no real client yet: they raise "not configured" (no base URL and key) or "pending onboarding".
    nsws_mode: Literal["mock", "sandbox", "production"] = "mock"
    digilocker_mode: Literal["mock", "sandbox", "production"] = "mock"
    esign_mode: Literal["mock", "sandbox", "production"] = "mock"
    sandes_mode: Literal["off", "mock", "sandbox", "production"] = "off"
    nsws_base_url: str = ""
    nsws_api_key: str = ""
    digilocker_base_url: str = ""
    digilocker_api_key: str = ""
    esign_base_url: str = ""
    esign_api_key: str = ""
    sandes_base_url: str = ""
    sandes_api_key: str = ""
    integration_calls_per_minute: int = 30
    integration_timeout_seconds: int = 10  # for future real clients; the mocks never wait
    payments_mode: Literal["mock", "sandbox", "production"] = "mock"
    payments_base_url: str = ""
    payments_api_key: str = ""

    # Fees and deposits (illustrative amounts, see app/fees.yaml). fee_due_days is provisional, not
    # a norm. The approval gate defaults to off: only the competent authority decides an outcome,
    # and placeholder amounts must not block a statutory decision.
    fee_due_days: int = 30
    fee_gates_approval: bool = False


@lru_cache
def get_settings() -> Settings:
    return Settings()

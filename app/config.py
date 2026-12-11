"""Runtime settings, read from environment variables (or a local .env file)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

try:  # optional: load .env when python-dotenv is installed
    from dotenv import load_dotenv

    load_dotenv(Path(__file__).resolve().parent.parent / ".env")
except ImportError:  # pragma: no cover
    pass


def _bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass
class Settings:
    # Module identity (fixed by the shared contract)
    module_id: str = "emergency"
    schema_version: str = "3.0"

    # Integration Hub. Empty HUB_URL = local mock hub (offline development).
    hub_url: str = field(default_factory=lambda: os.getenv("HUB_URL", "").rstrip("/"))
    hub_api_key: str = field(default_factory=lambda: os.getenv("HUB_API_KEY", ""))
    webhook_key: str = field(default_factory=lambda: os.getenv("WEBHOOK_KEY", ""))
    poll_interval_s: float = field(default_factory=lambda: float(os.getenv("HUB_POLL_INTERVAL_S", "2")))

    # Local mock partners (only used when HUB_URL is empty)
    mock_partners: bool = field(default_factory=lambda: _bool("MOCK_PARTNERS", True))
    mock_delay_s: float = field(default_factory=lambda: float(os.getenv("MOCK_DELAY_S", "0.8")))

    # LLM used by the agents. Provider: openai (any OpenAI-compatible API: OpenAI,
    # Gemini, Groq, OpenRouter, Ollama), anthropic, or none (rule-based only).
    llm_provider: str = field(default_factory=lambda: os.getenv("LLM_PROVIDER", "none").lower())
    llm_api_key: str = field(default_factory=lambda: os.getenv("LLM_API_KEY", ""))
    llm_model: str = field(default_factory=lambda: os.getenv("LLM_MODEL", ""))
    llm_base_url: str = field(default_factory=lambda: os.getenv("LLM_BASE_URL", "").rstrip("/"))
    llm_timeout_s: float = field(default_factory=lambda: float(os.getenv("LLM_TIMEOUT_S", "25")))
    # Optional: low / minimal for thinking models (e.g. Gemini 3), empty for models without reasoning
    # Extra models tried in order when the main model is busy or slow (comma-separated)
    llm_fallback_models: str = field(default_factory=lambda: os.getenv("LLM_FALLBACK_MODELS", "").strip())
    llm_reasoning_effort: str = field(default_factory=lambda: os.getenv("LLM_REASONING_EFFORT", "").strip())

    # Approvals: "auto" = the system records a simulated approval_ref automatically (no manual step);
    # "manual" = a person approves each action in the developer console (strict contract tests).
    approval_mode: str = field(default_factory=lambda: os.getenv("APPROVAL_MODE", "auto").lower())
    auto_approve_delay_s: float = field(default_factory=lambda: float(os.getenv("AUTO_APPROVE_DELAY_S", "1")))
    auto_close_after_s: float = field(default_factory=lambda: float(os.getenv("AUTO_CLOSE_AFTER_S", "15")))

    # Storage and demo behaviour
    db_path: str = field(default_factory=lambda: os.getenv("DB_PATH", "data/emergency.db"))
    scenario_id: str = field(default_factory=lambda: os.getenv("DEFAULT_SCENARIO_ID", "SCN-local-dev"))
    crew_step_s: float = field(default_factory=lambda: float(os.getenv("CREW_POSITION_INTERVAL_S", "2")))
    crew_demo_duration_s: float = field(default_factory=lambda: float(os.getenv("CREW_DEMO_DURATION_S", "30")))

    @property
    def local_hub(self) -> bool:
        return not self.hub_url

    @property
    def llm_enabled(self) -> bool:
        return self.llm_provider in {"openai", "anthropic"} and bool(self.llm_api_key or self.llm_base_url) and bool(self.llm_model)


settings = Settings()

"""AI-module deployment settings (kept out of the core config to avoid shared-file edits)."""
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[4]


class AISettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="TAXAI_", env_file=".env", extra="ignore")

    # Self-hosted Ollama-compatible endpoint (AI-12 privacy route). Deployment-level only, never per firm (SSRF).
    local_ai_url: str | None = None
    local_ai_model: str = "llama3.1"
    local_ai_timeout_s: float = 120.0
    anthropic_timeout_s: float = 600.0
    # Mistral La Plateforme (AI-12 alternative cloud route).
    mistral_api_key: str | None = None
    mistral_model: str = "mistral-medium-latest"
    mistral_api_url: str = "https://api.mistral.ai/v1"
    mistral_timeout_s: float = 300.0
    # Google Gemini via its OpenAI-compatible endpoint (free tier: Google AI Studio key).
    gemini_api_key: str | None = None
    gemini_model: str = "gemini-3.5-flash-lite"
    gemini_api_url: str = "https://generativelanguage.googleapis.com/v1beta/openai"
    gemini_timeout_s: float = 300.0
    anthropic_max_retries: int = 2
    # Curated law corpus (F-036); defaults to <repo>/corpus.
    corpus_dir: str = str(REPO_ROOT / "corpus")


@lru_cache
def ai_settings() -> AISettings:
    return AISettings()

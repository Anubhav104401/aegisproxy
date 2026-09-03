"""Pydantic Settings configuration loaded from environment / .env file."""

from functools import lru_cache

from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    """Application configuration.

    Every value can be overridden via an environment variable or a ``.env``
    file.  The container reads the same names, so a Compose ``environment:``
    block and a local ``.env`` stay interchangeable.
    """

    # --- LLM Provider Keys ---
    openai_api_key: str = ""
    anthropic_api_key: str = ""
    gemini_api_key: str = ""
    groq_api_key: str = ""
    mistral_api_key: str = ""
    cohere_api_key: str = ""
    xai_api_key: str = ""
    # --- Ollama ---
    ollama_base_url: str = "http://localhost:11434"
    # --- Default model tiers (used by the rule fallback & compressor) ---
    simple_model: str = "gpt-3.5-turbo"
    complex_model: str = "gpt-4o"
    # --- Redis (connection URL for AegisProxy's semantic cache) ---
    redis_url: str = "redis://localhost:6379"
    # --- Redis (discrete params for LiteLLM's built-in cache) ---
    redis_host: str = "localhost"
    redis_port: int = 6379
    redis_password: str = ""
    # --- LiteLLM response cache ---
    enable_cache: bool = False
    # --- Semantic Cache ---
    similarity_threshold: float = 0.92
    cache_ttl_seconds: int = 86400
    cache_max_entries: int = 50000
    cache_sweep_interval_seconds: int = 300
    # --- Vector index ---
    # "flat" is exact and fine to ~100k vectors; "hnsw" is the graph index
    # for larger corpora; "auto" promotes flat -> hnsw past the threshold.
    vector_index_kind: str = "auto"
    vector_hnsw_threshold: int = 50000
    vector_hnsw_m: int = 32
    vector_hnsw_ef_search: int = 64
    # --- Context Compression ---
    compress_threshold: int = 2000
    compress_keep_recent: int = 4
    compress_min_turns: int = 6
    compress_summary_model: str = "gpt-3.5-turbo"
    # --- Model Routing ---
    preferred_provider: str = "openai"
    model_catalog_path: str = "config/model_catalog.yaml"
    routing_rules_path: str = "config/routing_rules.yaml"
    # --- Intelligent router (ML) ---
    router_ml_enabled: bool = True
    router_model_path: str = "./data/models/router.npz"
    router_metrics_path: str = "./data/models/router_metrics.json"
    router_long_context_tokens: int = 4000
    router_log_decisions: bool = True
    # --- Contextual bandit (online model selection) ---
    router_bandit_enabled: bool = True
    router_bandit_path: str = "./data/models/bandit.npz"
    router_bandit_alpha: float = 0.35
    router_bandit_save_every: int = 25
    # Replay recorded outcomes into a cold bandit at startup, so a deploy
    # does not throw away everything the previous process learned.
    router_bandit_warm_start: bool = True
    # --- Logging ---
    log_level: str = "INFO"
    log_json: bool = True
    # --- Storage Paths ---
    sqlite_db_path: str = "./data/telemetry.db"
    faiss_index_path: str = "./data/faiss.index"
    history_retention_days: int = 90
    # --- OpenAI base URL (for testing / custom endpoints) ---
    openai_base_url: str = "https://api.openai.com/v1"
    # --- Adaptive Threshold ---
    adaptive_threshold_enabled: bool = True
    adaptive_threshold_window: int = 100
    adaptive_threshold_min: float = 0.70
    adaptive_threshold_max: float = 0.98
    adaptive_threshold_interval_seconds: int = 900
    # --- Test Mode ---
    test_mode: bool = False
    # --- Security / multi-tenancy ---
    # When empty the proxy is open (single-tenant local mode). Set an admin
    # key to lock the control plane down; set require_auth to force every
    # caller to present a tenant key on /v1 as well.
    admin_api_key: str = ""
    require_auth: bool = False
    redact_pii: bool = True
    store_prompt_previews: bool = True
    dashboard_enabled: bool = True
    # Allow unauthenticated reads of analytics/history even when an admin
    # key is set. Only for deployments behind their own SSO proxy - the
    # observability surface carries real (redacted) prompt text.
    dashboard_public: bool = False
    cors_allow_origins: str = "*"
    # --- Governance: rate limits & budgets (0 = unlimited) ---
    default_rpm_limit: int = 0
    default_tpm_limit: int = 0
    default_daily_budget_usd: float = 0.0
    default_monthly_budget_usd: float = 0.0
    budget_enforcement: bool = True
    # --- Resilience: circuit breaker ---
    breaker_enabled: bool = True
    breaker_failure_threshold: int = 5
    breaker_reset_seconds: int = 60
    breaker_half_open_probes: int = 2
    # --- Observability ---
    metrics_enabled: bool = True
    enable_otel: bool = False
    otel_endpoint: str = "http://localhost:4317"

    model_config = {"env_file": ".env", "env_file_encoding": "utf-8", "extra": "ignore"}

    # --- Property aliases for backward compatibility & Phase 4 spec ---
    @property
    def context_compression_threshold_tokens(self) -> int:
        return self.compress_threshold

    @property
    def compression_min_turns(self) -> int:
        return self.compress_min_turns

    @property
    def compression_recent_turns_to_keep(self) -> int:
        return self.compress_keep_recent

    @property
    def cors_origins(self) -> list[str]:
        raw = (self.cors_allow_origins or "*").strip()
        if raw == "*":
            return ["*"]
        return [origin.strip() for origin in raw.split(",") if origin.strip()]


@lru_cache
def get_settings() -> Settings:
    """Return a cached Settings instance."""
    return Settings()

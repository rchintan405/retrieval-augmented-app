from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")

    database_url: str = "postgresql://raguser:ragpassword@localhost:5432/ragdemo"

    anthropic_api_key: str
    openai_api_key: str

    # Sonnet 5 by default — fast enough for iterating during development.
    # Swap via env var; no code change needed.
    generation_model: str = "claude-sonnet-5"

    # embedding_dimensions must match the VECTOR(N) column in db/schema.sql.
    # Changing embedding_model to one with a different output size requires
    # updating both the schema and re-embedding every stored chunk.
    embedding_model: str = "text-embedding-3-small"
    embedding_dimensions: int = 1536

    chunk_size_tokens: int = 500
    chunk_overlap_tokens: int = 50
    csv_rows_per_chunk: int = 20

    retrieval_top_k: int = 5

    max_upload_mb: int = 20
    max_upload_pages: int = 200

    # Auth configuration
    jwt_secret: str = "rag-demo-secret-key-change-in-production-12345"
    jwt_algorithm: str = "HS256"
    jwt_expiry_seconds: int = 86400  # 24 hours
    admin_username: str = "admin@gmail.com"
    admin_password: str = "adminpassword"


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()

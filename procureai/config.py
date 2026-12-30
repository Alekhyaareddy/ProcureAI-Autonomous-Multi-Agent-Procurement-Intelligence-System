"""Environment-backed application settings with safe local defaults."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

# Load local configuration without overriding values already supplied by the host.
load_dotenv(Path(__file__).resolve().parents[1] / ".env", override=False)


def _csv_env(name: str, default: str = "") -> tuple[str, ...]:
    return tuple(value.strip() for value in os.getenv(name, default).split(",") if value.strip())


@dataclass(frozen=True)
class Settings:
    database_path: Path = Path(os.getenv("DATABASE_PATH", "data/generated/procureai_master.sqlite"))
    document_storage_path: Path = Path(os.getenv("DOCUMENT_STORAGE_PATH", "data/documents/uploads"))
    generated_documents_path: Path = Path(os.getenv("GENERATED_DOCUMENTS_PATH", "data/documents/generated"))
    chroma_path: Path = Path(os.getenv("CHROMA_PATH", "data/chroma_db"))
    knowledge_base_path: Path = Path(os.getenv("KNOWLEDGE_BASE_PATH", "data/knowledge_base"))
    model_path: Path = Path(os.getenv("MODEL_PATH", "data/models"))
    gemini_api_key: str | None = field(default=os.getenv("GEMINI_API_KEY") or None, repr=False)
    gemini_model: str = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
    llm_provider: str = os.getenv("LLM_PROVIDER", "gemini" if os.getenv("GEMINI_API_KEY") else "mock").strip().lower()
    embedding_model: str = os.getenv("EMBEDDING_MODEL", "sentence-transformers/all-MiniLM-L6-v2")
    max_upload_bytes: int = int(os.getenv("MAX_UPLOAD_BYTES", str(20 * 1024 * 1024)))
    allowed_origins: tuple[str, ...] = _csv_env(
        "ALLOWED_ORIGINS", "http://localhost:8501,http://127.0.0.1:8501"
    )


settings = Settings()

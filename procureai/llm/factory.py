"""Create the configured Gemini or offline mock provider without exposing keys."""
from procureai.config import settings
from procureai.llm.mock import MockLLMProvider
from procureai.llm.provider import ProviderUnavailable

def get_provider():
    if settings.llm_provider == "mock": return MockLLMProvider()
    if settings.llm_provider == "gemini":
        from procureai.llm.gemini import GeminiProvider
        return GeminiProvider()
    raise ProviderUnavailable(f"Unsupported LLM_PROVIDER: {settings.llm_provider}")

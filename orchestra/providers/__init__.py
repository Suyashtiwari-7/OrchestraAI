"""OrchestraAI — Providers Package & Shared Pool Factory."""

from typing import Optional

from ..config import ProviderName, api_keys
from .base import AuthenticationError, BaseProvider


def build_provider_pool() -> dict[ProviderName, Optional[BaseProvider]]:
    """Create configured provider instances cleanly across router and classifier."""
    from .groq_provider import GroqProvider
    from .nvidia_provider import NvidiaProvider
    from .ollama_provider import OllamaProvider
    from .gemini_provider import GeminiProvider
    from .openrouter_provider import OpenRouterProvider

    key_status = api_keys.validate()
    pool: dict[ProviderName, Optional[BaseProvider]] = {}

    specs = (
        (ProviderName.NVIDIA_NIM, lambda k: NvidiaProvider(api_key=k)),
        (ProviderName.GROQ, lambda k: GroqProvider(api_key=k)),
        (ProviderName.GEMINI, lambda k: GeminiProvider(api_key=k)),
        (ProviderName.OPENROUTER, lambda k: OpenRouterProvider(api_key=k)),
        (ProviderName.OLLAMA, lambda k: OllamaProvider(host=k)),
    )
    for prov_enum, factory in specs:
        if key_status.get(prov_enum):
            try:
                pool[prov_enum] = factory(api_keys.get_key(prov_enum))
            except AuthenticationError:
                pool[prov_enum] = None
        else:
            pool[prov_enum] = None

    return pool

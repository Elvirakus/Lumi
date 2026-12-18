"""Паттерн Factory Method: создание моделей вместе с их защитой и обнаружение доступных моделей."""
from abc import ABC, abstractmethod
from dataclasses import dataclass, replace

from adapters import CohereAdapter, DemoAdapter, GeminiAdapter, GroqAdapter, LLMProvider, OpenRouterAdapter
from config import Settings
from core import ModelProfile, ProviderError
from proxies import CachingProxy, DailyLimitProxy, RateLimitProxy


class ProviderCreator(ABC):
    def __init__(self, profile: ModelProfile):
        self.profile = profile

    @abstractmethod
    def create_adapter(self, api_key: str) -> LLMProvider:
        """Фабричный метод: вернуть адаптер нужной компании."""

    def needs_key(self) -> bool:
        return True

    def build(self, api_key: str, usage, cache_store, cache_ttl_sec: int) -> LLMProvider:
        adapter = self.create_adapter(api_key)
        limited = RateLimitProxy(adapter, max_requests=self.profile.rpm)
        counted = DailyLimitProxy(limited, usage)
        return CachingProxy(counted, cache_store, ttl_sec=cache_ttl_sec)


class GroqCreator(ProviderCreator):
    def create_adapter(self, api_key: str) -> LLMProvider:
        return GroqAdapter(self.profile, api_key)


class GeminiCreator(ProviderCreator):
    def create_adapter(self, api_key: str) -> LLMProvider:
        return GeminiAdapter(self.profile, api_key)


class CohereCreator(ProviderCreator):
    def create_adapter(self, api_key: str) -> LLMProvider:
        return CohereAdapter(self.profile, api_key)


class OpenRouterCreator(ProviderCreator):
    def create_adapter(self, api_key: str) -> LLMProvider:
        return OpenRouterAdapter(self.profile, api_key)


class DemoCreator(ProviderCreator):
    def create_adapter(self, api_key: str) -> LLMProvider:
        return DemoAdapter(self.profile)

    def needs_key(self) -> bool:
        return False


PROFILES = (
    ModelProfile(
        name="groq", title="Groq", company="Groq", model="openai/gpt-oss-20b",
        key_name="GROQ_API_KEY", tier="light",
        strengths="короткие и простые вопросы, где важна скорость",
        daily_limit=1000, rpm=30,
    ),
    ModelProfile(
        name="groq-pro", title="Groq Pro", company="Groq", model="openai/gpt-oss-120b",
        key_name="GROQ_API_KEY", tier="heavy",
        strengths="сложные задачи: код, анализ, подробные объяснения",
        daily_limit=1000, rpm=30,
    ),
    ModelProfile(
        name="qwen", title="Qwen", company="Groq", model="qwen/qwen3.8-27b",
        key_name="GROQ_API_KEY", tier="heavy",
        strengths="математика, логика и задачи с вычислениями",
        daily_limit=1000, rpm=30,
    ),
    ModelProfile(
        name="gemini", title="Gemini", company="Google", model="gemini-flash-lite-latest",
        key_name="GEMINI_API_KEY", tier="heavy",
        strengths="переводы, казахский язык, творческие и учебные тексты",
        daily_limit=200, rpm=10,
    ),
    ModelProfile(
        name="cohere", title="Cohere", company="Cohere", model="command-a-03-2025",
        key_name="COHERE_API_KEY", tier="heavy",
        strengths="пересказ и сокращение текста, деловые письма, резюме",
        daily_limit=30, rpm=20,
    ),
    ModelProfile(
        name="openrouter", title="OpenRouter", company="OpenRouter", model="openrouter/free",
        key_name="OPENROUTER_API_KEY", tier="light",
        strengths="запасная универсальная модель, когда другие недоступны",
        daily_limit=50, rpm=20,
    ),
)

CREATOR_FOR: dict[str, type[ProviderCreator]] = {
    "groq": GroqCreator,
    "groq-pro": GroqCreator,
    "qwen": GroqCreator,
    "gemini": GeminiCreator,
    "cohere": CohereCreator,
    "openrouter": OpenRouterCreator,
}

CATALOG = tuple((profile, CREATOR_FOR[profile.name]) for profile in PROFILES)


@dataclass(frozen=True)
class Discovery:
    providers: list[LLMProvider]
    missing: list[tuple[ModelProfile, str]]


class ModelRegistry:
    def __init__(self, settings: Settings, catalog=CATALOG):
        self.settings = settings
        self.catalog = catalog

    def profile(self, base: ModelProfile) -> ModelProfile:
        prefix = base.name.upper().replace("-", "_")
        return replace(
            base,
            model=self.settings.override(f"{prefix}_MODEL", base.model),
            daily_limit=self.settings.override(f"{prefix}_DAILY_LIMIT", base.daily_limit),
            rpm=self.settings.override(f"{prefix}_RPM", base.rpm),
        )

    def creator(self, profile: ModelProfile, creator_class: type[ProviderCreator]) -> ProviderCreator:
        if self.settings.demo:
            return DemoCreator(profile)
        return creator_class(profile)

    def discover(self, usage, cache_store) -> Discovery:
        providers, missing = [], []
        ttl = self.settings.cache_ttl_minutes * 60
        for base, creator_class in self.catalog:
            profile = self.profile(base)
            creator = self.creator(profile, creator_class)
            key = self.settings.api_key(profile.key_name)
            if creator.needs_key() and not key:
                missing.append((profile, f"нет ключа {profile.key_name}"))
                continue
            try:
                providers.append(creator.build(key, usage, cache_store, ttl))
            except ProviderError as error:
                missing.append((profile, str(error)))
        return Discovery(providers, missing)

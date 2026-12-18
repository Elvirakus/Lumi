from adapters import CohereAdapter, DemoAdapter, GeminiAdapter, GroqAdapter
from config import Settings
from factory import (
    CATALOG,
    CohereCreator,
    GeminiCreator,
    GroqCreator,
    ModelRegistry,
    ProviderCreator,
)
from proxies import CachingProxy, DailyLimitProxy, RateLimitProxy, UsageCounter
from tests.conftest import profile


def test_each_creator_makes_its_own_adapter():
    cases = [(GroqCreator, GroqAdapter), (GeminiCreator, GeminiAdapter), (CohereCreator, CohereAdapter)]
    for creator_class, adapter_class in cases:
        assert isinstance(creator_class(profile()).create_adapter("key"), adapter_class)


def test_build_wraps_adapter_in_proxy_chain(store):
    model = GroqCreator(profile(rpm=7)).build("key", UsageCounter(store), store, 600)
    assert isinstance(model, CachingProxy)
    assert isinstance(model.inner, DailyLimitProxy)
    assert isinstance(model.inner.inner, RateLimitProxy)
    assert isinstance(model.unwrap(), GroqAdapter)
    assert model.inner.inner.max_requests == 7
    assert model.ttl_sec == 600


def test_all_catalog_creators_are_factory_methods():
    assert len(CATALOG) == 6
    assert all(issubclass(creator, ProviderCreator) for _, creator in CATALOG)


def test_registry_connects_only_models_with_keys(store):
    settings = Settings(data_dir=store.folder, api_keys={"GROQ_API_KEY": "k"})
    found = ModelRegistry(settings).discover(UsageCounter(store), store)
    assert [p.name for p in found.providers] == ["groq", "groq-pro", "qwen"]
    assert {p.name for p, _ in found.missing} == {"gemini", "cohere", "openrouter"}


def test_demo_mode_needs_no_keys(store):
    found = ModelRegistry(Settings(demo=True)).discover(UsageCounter(store), store)
    assert len(found.providers) == 6 and not found.missing
    assert all(isinstance(p.unwrap(), DemoAdapter) for p in found.providers)


def test_model_and_limits_can_be_overridden(store):
    settings = Settings(api_keys={"GROQ_API_KEY": "k"},
                        overrides={"GROQ_MODEL": "new-model", "GROQ_DAILY_LIMIT": "5", "GROQ_RPM": "oops"})
    groq = ModelRegistry(settings).discover(UsageCounter(store), store).providers[0]
    assert groq.profile.model == "new-model"
    assert groq.daily_limit == 5
    assert groq.profile.rpm == 30

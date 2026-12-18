import pytest

from core import ProviderError
from observers import EventType, GatewayEvent, StatsObserver
from proxies import UsageCounter
from strategies import (
    ComplexityStrategy,
    FallbackStrategy,
    FastestStrategy,
    FixedStrategy,
    QuotaAwareStrategy,
    RoundRobinStrategy,
    RoutingStrategy,
    SmartStrategy,
    TaskTypeStrategy,
)
from tests.conftest import FakeModel
from tests.samples.labeled_questions import LABELED_QUESTIONS, accuracy


@pytest.fixture
def models():
    return [FakeModel("groq", "light"), FakeModel("groq-pro", "heavy"), FakeModel("qwen", "heavy"),
            FakeModel("gemini", "heavy"), FakeModel("cohere", "heavy"), FakeModel("openrouter", "light")]


def names(route):
    return [p.name for p in route.providers]


def test_all_strategies_share_one_interface(models, store):
    strategies = [FixedStrategy("gemini"), RoundRobinStrategy(), ComplexityStrategy(), TaskTypeStrategy(),
                  QuotaAwareStrategy(UsageCounter(store)), FastestStrategy(StatsObserver(store)), SmartStrategy()]
    for strategy in strategies:
        assert isinstance(strategy, RoutingStrategy)
        provider, reason = strategy.choose(models, "Привет")
        assert provider in models and reason


def test_fixed_strategy_and_missing_model(models):
    assert FixedStrategy("cohere").choose(models, "q")[0].name == "cohere"
    provider, reason = FixedStrategy("nope").choose(models, "q")
    assert provider.name == "groq" and "недоступна" in reason


def test_round_robin_cycles(models):
    strategy = RoundRobinStrategy()
    picked = [strategy.choose(models[:2], "q")[0].name for _ in range(3)]
    assert picked == ["groq", "groq-pro", "groq"]


@pytest.mark.parametrize("prompt,expected", [
    ("Привет! Как дела?", "groq"),
    ("Напиши код на Python, который сортирует список", "groq-pro"),
])
def test_complexity_strategy(models, prompt, expected):
    assert ComplexityStrategy().choose(models, prompt)[0].name == expected


def test_complexity_accuracy_on_labeled_questions():
    score, errors = accuracy(ComplexityStrategy())
    assert len(LABELED_QUESTIONS) == 26
    assert score == 1.0, errors


@pytest.mark.parametrize("prompt,expected", [
    ("Переведи на английский: доброе утро", "gemini"),
    ("Сәлем! Қалайсың?", "gemini"),
    ("Перескажи кратко этот текст", "cohere"),
    ("Реши уравнение x^2 - 4 = 0", "qwen"),
    ("Почему в моём коде ошибка?", "groq-pro"),
    ("Сочини стих про осень", "gemini"),
    ("Какая столица Франции?", "groq"),
])
def test_task_type_strategy(models, prompt, expected):
    assert TaskTypeStrategy().choose(models, prompt)[0].name == expected


@pytest.mark.parametrize("prompt", ["Что такое кодекс?", "Где получить багаж?", "Стихия огня"])
def test_task_type_matches_whole_words(models, prompt):
    assert TaskTypeStrategy().choose(models, prompt)[0].name == "groq"


def test_quota_aware_picks_model_with_most_left(models, store):
    usage = UsageCounter(store)
    for _ in range(90):
        usage.add("groq")
    picked = QuotaAwareStrategy(usage).choose(models[:2], "q")[0]
    assert picked.name == "groq-pro"


def test_quota_aware_with_zero_limit(store):
    empty = FakeModel("empty", daily_limit=0)
    assert QuotaAwareStrategy(UsageCounter(store)).share(empty) == 0.0


def test_fastest_tries_unmeasured_then_fastest(models, store):
    stats = StatsObserver(store)
    strategy = FastestStrategy(stats)
    assert strategy.choose(models[:2], "q")[0].name == "groq"
    stats.update(GatewayEvent(EventType.ANSWER, "groq", seconds=2.0, level="простой", tier="light"))
    stats.update(GatewayEvent(EventType.ANSWER, "groq-pro", seconds=0.5, level="простой", tier="heavy"))
    assert strategy.choose(models[:2], "q")[0].name == "groq-pro"


def test_smart_strategy_uses_dispatcher_answer(models):
    models[0].reply = "cohere"
    provider, reason = SmartStrategy().choose(models, "Сократи письмо")
    assert provider.name == "cohere" and "диспетчер" in reason


def test_smart_strategy_prefers_longest_name(models):
    models[0].reply = "Лучше всего groq-pro"
    assert SmartStrategy().choose(models, "q")[0].name == "groq-pro"


def test_smart_strategy_falls_back_to_rules(models):
    models[0].reply = "не знаю"
    assert SmartStrategy().choose(models, "Привет")[0].name == "groq"
    models[0].error = ProviderError("down")
    provider, reason = SmartStrategy().choose(models, "Напиши код на Python для сортировки")
    assert provider.name == "groq-pro" and "недоступен" in reason


def test_fallback_builds_queue_light_models_first(models):
    route = FallbackStrategy(FixedStrategy("gemini")).route(models, "q")
    assert names(route)[0] == "gemini"
    assert names(route)[1:3] == ["groq", "openrouter"]
    assert len(route.providers) == len(models)


def test_without_fallback_route_has_one_model(models):
    assert len(ComplexityStrategy().route(models, "q").providers) == 1

import threading

import pytest

from core import ProviderError
from gateway import AllModelsFailed, Gateway
from observers import EventType, Observer
from proxies import DailyLimitExceeded
from strategies import ComplexityStrategy, FallbackStrategy, FixedStrategy
from tests.conftest import FakeModel, broken


class Recorder(Observer):
    def __init__(self):
        self.events = []

    def update(self, event):
        self.events.append(event.type)


def gateway(models, strategy=None, disabled=lambda: set()):
    gw = Gateway(models, strategy or FallbackStrategy(ComplexityStrategy()), disabled)
    recorder = Recorder()
    gw.attach(recorder)
    return gw, recorder


def test_answer_has_model_reason_and_trace():
    gw, recorder = gateway([FakeModel("groq", "light", reply="Привет!"), FakeModel("groq-pro", "heavy")])
    result = gw.ask("Привет! Как дела?")
    assert (result.text, result.provider, result.level) == ("Привет!", "groq", "простой")
    assert not result.fallback and not result.cached
    assert [s.pattern for s in result.trace] == ["Strategy", "Adapter", "Observer"]
    assert recorder.events == [EventType.ANSWER]


def test_fallback_after_error_and_limit():
    models = [FakeModel("groq", "light", error=DailyLimitExceeded("лимит")), broken("openrouter"),
              FakeModel("groq-pro", "heavy", reply="запасной ответ")]
    gw, recorder = gateway(models)
    result = gw.ask("Привет")
    assert result.provider == "groq-pro" and result.fallback
    assert recorder.events == [EventType.LIMIT, EventType.ERROR, EventType.ANSWER, EventType.FALLBACK]
    assert [s.ok for s in result.trace[1:3]] == [False, False]


def test_empty_answer_counts_as_failure():
    gw, recorder = gateway([FakeModel("groq", reply="  "), FakeModel("openrouter", reply="ok")])
    assert gw.ask("Привет").provider == "openrouter"
    assert recorder.events[0] is EventType.ERROR


def test_all_models_failed():
    gw, recorder = gateway([broken("a"), broken("b")])
    with pytest.raises(AllModelsFailed) as info:
        gw.ask("q")
    assert len(info.value.errors) == 2
    assert recorder.events[-1] is EventType.FAILED


def test_without_fallback_only_one_model_is_tried():
    healthy = FakeModel("groq-pro", "heavy")
    gw, _ = gateway([broken("groq"), healthy], strategy=ComplexityStrategy())
    with pytest.raises(AllModelsFailed):
        gw.ask("Привет")
    assert healthy.calls == []


def test_strategy_can_be_changed_at_runtime():
    gw, _ = gateway([FakeModel("groq"), FakeModel("cohere", "heavy")])
    gw.set_strategy(FixedStrategy("cohere"))
    assert gw.ask("Привет").provider == "cohere"


def test_disabled_models_are_skipped():
    gw, _ = gateway([FakeModel("groq"), FakeModel("openrouter")], disabled=lambda: {"groq"})
    assert gw.ask("Привет").provider == "openrouter"
    gw_all_off, _ = gateway([FakeModel("groq")], disabled=lambda: {"groq"})
    with pytest.raises(ProviderError, match="отключены"):
        gw_all_off.ask("q")


def test_gateway_needs_models():
    with pytest.raises(ProviderError):
        Gateway([], ComplexityStrategy())


def test_parallel_requests_share_limits(system, user):
    gw = system.gateway()
    errors = []

    def ask(index):
        try:
            system.access(gw, user).ask(f"вопрос {index}")
        except Exception as error:
            errors.append(error)

    threads = [threading.Thread(target=ask, args=(i,)) for i in range(10)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert not errors
    assert system.users.usage(user)[0] == 10
    assert system.stats.summary()["answers"] == 10

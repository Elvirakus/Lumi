import pytest

from core import AccessDenied
from proxies import CachingProxy, DailyLimitExceeded, DailyLimitProxy, RateLimitExceeded, RateLimitProxy, UsageCounter
from tests.conftest import FakeModel


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def test_proxy_keeps_model_interface():
    model = FakeModel("groq", daily_limit=9)
    proxy = RateLimitProxy(model, max_requests=3)
    assert (proxy.name, proxy.tier, proxy.daily_limit) == ("groq", "light", 9)


def test_rate_limit_blocks_extra_requests_and_resets():
    clock = Clock()
    proxy = RateLimitProxy(FakeModel(), max_requests=2, clock=clock)
    proxy.generate("1")
    proxy.generate("2")
    with pytest.raises(RateLimitExceeded):
        proxy.generate("3")
    clock.now += 61
    assert proxy.generate("4").text == "ответ"


def test_daily_limit_counts_only_successful_calls(store):
    usage = UsageCounter(store)
    proxy = DailyLimitProxy(FakeModel(daily_limit=2), usage)
    proxy.generate("1")
    proxy.generate("2")
    with pytest.raises(DailyLimitExceeded, match="2/2"):
        proxy.generate("3")
    assert usage.used("light") == 2


def test_daily_limit_is_shared_between_proxy_instances(store):
    usage = UsageCounter(store)
    DailyLimitProxy(FakeModel(daily_limit=1), usage).generate("1")
    with pytest.raises(DailyLimitExceeded):
        DailyLimitProxy(FakeModel(daily_limit=1), UsageCounter(store)).generate("2")


def test_cache_returns_saved_answer_without_calling_model(store):
    model = FakeModel()
    proxy = CachingProxy(model, store)
    first = proxy.generate("Привет")
    second = proxy.generate("  привет ")
    assert not first.cached and second.cached
    assert len(model.calls) == 1
    assert "кэш: ответ найден" in second.trace[0].text


def test_cache_expires(store):
    clock = Clock()
    model = FakeModel()
    proxy = CachingProxy(model, store, ttl_sec=60, clock=clock)
    proxy.generate("q")
    clock.now += 61
    assert not proxy.generate("q").cached
    assert len(model.calls) == 2


def test_empty_answers_are_not_cached(store):
    model = FakeModel(reply="  ")
    proxy = CachingProxy(model, store)
    proxy.generate("q")
    proxy.generate("q")
    assert len(model.calls) == 2


def test_cache_is_separate_for_each_model(store):
    CachingProxy(FakeModel("a", reply="A"), store).generate("q")
    assert CachingProxy(FakeModel("b", reply="B"), store).generate("q").text == "B"


def test_trace_shows_whole_proxy_chain(store):
    chain = CachingProxy(DailyLimitProxy(RateLimitProxy(FakeModel(), 5), UsageCounter(store)), store)
    steps = [s.pattern + ": " + s.text for s in chain.generate("q").trace]
    assert steps[0].startswith("Proxy: кэш")
    assert steps[1].startswith("Proxy: дневной лимит")
    assert steps[2].startswith("Proxy: лимит в минуту")
    assert steps[3] == "Adapter: fake"


def test_access_proxy_requires_login(system):
    proxy = system.access(system.gateway(), None)
    with pytest.raises(AccessDenied, match="Войдите"):
        proxy.ask("Привет")


def test_access_proxy_checks_personal_limit(system, user):
    system.admin.set_user_daily_limit(2)
    proxy = system.access(system.gateway(), user)
    proxy.ask("один")
    proxy.ask("два")
    with pytest.raises(AccessDenied, match="2 из 2"):
        proxy.ask("три")


def test_cached_answers_do_not_spend_personal_limit(system, user):
    proxy = system.access(system.gateway(), user)
    proxy.ask("Привет")
    proxy.ask("Привет")
    assert system.users.usage(user)[0] == 1


def test_access_proxy_rejects_too_long_and_empty_questions(system, user):
    proxy = system.access(system.gateway(), user)
    with pytest.raises(AccessDenied, match="слишком длинный"):
        proxy.ask("а" * (system.settings.max_prompt_chars + 1))
    with pytest.raises(AccessDenied, match="пустой"):
        proxy.ask("   ")


def test_admin_has_no_personal_limit(system, admin):
    system.admin.set_user_daily_limit(1)
    proxy = system.access(system.gateway(), admin)
    proxy.ask("один")
    proxy.ask("два")


def test_access_proxy_adds_first_trace_step(system, user):
    result = system.access(system.gateway(), user).ask("Привет")
    assert result.trace[0].pattern == "Proxy" and "доступ разрешён" in result.trace[0].text

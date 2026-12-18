"""Шлюз и сборка системы: соединяет стратегию, заместителей, адаптеры и наблюдателей."""
import time

from accounts import ChatService, SessionService, UserService
from adapters import LLMProvider
from config import Settings, load_settings
from core import GatewayResult, LimitExceeded, ProviderError, TraceStep
from factory import ModelRegistry
from observers import AuditLogObserver, EventType, GatewayEvent, StatsObserver, Subject
from proxies import UsageCounter, UserAccessProxy
from storage import Store, open_store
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


class AllModelsFailed(ProviderError):
    def __init__(self, errors: list[str]):
        super().__init__("Ни одна модель не ответила: " + "; ".join(errors))
        self.errors = errors


class Gateway(Subject):
    def __init__(self, providers: list[LLMProvider], strategy: RoutingStrategy, disabled=lambda: set()):
        super().__init__()
        if not providers:
            raise ProviderError("Нет ни одной подключённой модели")
        self.providers = providers
        self.strategy = strategy
        self._disabled = disabled
        self._scorer = ComplexityStrategy()

    def set_strategy(self, strategy: RoutingStrategy) -> None:
        self.strategy = strategy

    def active(self) -> list[LLMProvider]:
        disabled = self._disabled()
        active = [provider for provider in self.providers if provider.name not in disabled]
        if not active:
            raise ProviderError("Все модели отключены администратором")
        return active

    def ask(self, prompt: str, user: str = "") -> GatewayResult:
        level = self._scorer.level(prompt)
        route = self.strategy.route(self.active(), prompt)
        trace = [TraceStep("Strategy", f"{self.strategy.title}: {route.reason}")]
        errors: list[str] = []
        for attempt, provider in enumerate(route.providers):
            started = time.perf_counter()
            try:
                response = provider.generate(prompt)
            except LimitExceeded as error:
                self._failed(EventType.LIMIT, provider, user, str(error), errors, trace)
                continue
            except ProviderError as error:
                self._failed(EventType.ERROR, provider, user, str(error), errors, trace)
                continue
            if not response.text.strip():
                self._failed(EventType.ERROR, provider, user, f"{provider.title}: пустой ответ", errors, trace)
                continue
            seconds = time.perf_counter() - started
            kind = EventType.CACHE_HIT if response.cached else EventType.ANSWER
            self.notify(GatewayEvent(kind, provider.name, user, seconds, level, provider.tier))
            if attempt:
                self.notify(GatewayEvent(EventType.FALLBACK, provider.name, user, detail=f"попытка {attempt + 1}"))
            trace += response.trace
            trace.append(TraceStep("Observer", f"событие «{kind.value}» отправлено {len(self.observers)} подписчикам"))
            return GatewayResult(
                text=response.text, provider=provider.name, title=provider.title,
                strategy=self.strategy.title, reason=route.reason, level=level,
                seconds=seconds, cached=response.cached, fallback=attempt > 0, trace=trace,
            )
        self.notify(GatewayEvent(EventType.FAILED, user=user, detail="; ".join(errors)))
        raise AllModelsFailed(errors)

    def _failed(self, kind, provider, user, message, errors, trace) -> None:
        errors.append(message)
        trace.append(TraceStep("Proxy" if kind is EventType.LIMIT else "Adapter", message, ok=False))
        self.notify(GatewayEvent(kind, provider.name, user, detail=message))


STRATEGIES = {
    "complexity": "По сложности",
    "task": "По типу задачи",
    "smart": "Умная (ИИ-диспетчер)",
    "quota": "Бережём лимиты",
    "fastest": "Самая быстрая",
    "round_robin": "По очереди",
    "fixed": "Конкретная модель",
}


class AdminSettings:
    collection, key = "settings", "admin"

    def __init__(self, store: Store):
        self.store = store

    def load(self) -> dict:
        return self.store.get(self.collection, self.key, {})

    def disabled_models(self) -> set[str]:
        return set(self.load().get("disabled_models", []))

    def set_disabled_models(self, names: set[str]) -> None:
        self.store.update(self.collection, self.key, lambda s: {**s, "disabled_models": sorted(names)}, {})

    def hide_personal_data(self) -> bool:
        return bool(self.load().get("hide_personal_data", True))

    def set_hide_personal_data(self, enabled: bool) -> None:
        self.store.update(self.collection, self.key, lambda s: {**s, "hide_personal_data": bool(enabled)}, {})

    def set_user_daily_limit(self, limit: int) -> None:
        self.store.update(self.collection, self.key, lambda s: {**s, "user_daily_limit": int(limit)}, {})


class LumiSystem:
    def __init__(self, settings: Settings | None = None, store: Store | None = None, registry=None):
        self.settings = settings or load_settings()
        self.store = store or open_store(self.settings)
        self.usage = UsageCounter(self.store)
        self.stats = StatsObserver(self.store)
        self.audit = AuditLogObserver(self.store)
        self.users = UserService(self.store, self.settings)
        self.chats = ChatService(self.store)
        self.sessions = SessionService(self.store, self.settings.remember_days)
        self.admin = AdminSettings(self.store)
        discovery = (registry or ModelRegistry(self.settings)).discover(self.usage, self.store)
        self.providers = discovery.providers
        self.missing = discovery.missing

    def strategy(self, key: str, model: str = "", fallback: bool = True) -> RoutingStrategy:
        builders = {
            "complexity": ComplexityStrategy,
            "task": TaskTypeStrategy,
            "smart": SmartStrategy,
            "quota": lambda: QuotaAwareStrategy(self.usage),
            "fastest": lambda: FastestStrategy(self.stats),
            "round_robin": RoundRobinStrategy,
            "fixed": lambda: FixedStrategy(model or self.providers[0].name),
        }
        strategy = builders.get(key, ComplexityStrategy)()
        return FallbackStrategy(strategy) if fallback else strategy

    def gateway(self, strategy: RoutingStrategy | None = None) -> Gateway:
        gateway = Gateway(self.providers, strategy or self.strategy("complexity"), self.admin.disabled_models)
        gateway.attach(self.stats)
        gateway.attach(self.audit)
        return gateway

    def access(self, gateway: Gateway, email: str | None) -> UserAccessProxy:
        return UserAccessProxy(gateway, self.users, email, self.settings.max_prompt_chars,
                               self.admin.hide_personal_data())

    def clear_cache(self) -> None:
        self.store.clear("cache")

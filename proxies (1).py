"""Паттерн Proxy: заместители модели и шлюза, которые контролируют доступ."""
import hashlib
import re
import threading
import time
from datetime import date

from adapters import LLMProvider
from core import AccessDenied, GatewayResult, LimitExceeded, LLMResponse, ProviderError, TraceStep
from filters import PromptRequest, build_chain
from storage import Store


class UsageCounter:
    collection = "usage"

    def __init__(self, store: Store):
        self.store = store

    @staticmethod
    def today() -> str:
        return date.today().isoformat()

    def used(self, model: str) -> int:
        return self.store.get(self.collection, self.today(), {}).get(model, 0)

    def add(self, model: str) -> int:
        def change(counts):
            counts[model] = counts.get(model, 0) + 1
            return counts

        return self.store.update(self.collection, self.today(), change, {})[model]


class RateLimitExceeded(LimitExceeded):
    pass


class DailyLimitExceeded(LimitExceeded):
    pass


class ProviderProxy(LLMProvider):
    def __init__(self, inner: LLMProvider):
        self.inner = inner
        self.profile = inner.profile

    def unwrap(self) -> LLMProvider:
        return self.inner.unwrap() if isinstance(self.inner, ProviderProxy) else self.inner


class RateLimitProxy(ProviderProxy):
    def __init__(self, inner: LLMProvider, max_requests: int, period_sec: float = 60.0, clock=time.monotonic):
        super().__init__(inner)
        self.max_requests = max_requests
        self.period_sec = period_sec
        self._clock = clock
        self._calls: list[float] = []
        self._lock = threading.Lock()

    def generate(self, prompt: str) -> LLMResponse:
        with self._lock:
            now = self._clock()
            self._calls = [moment for moment in self._calls if now - moment < self.period_sec]
            if len(self._calls) >= self.max_requests:
                raise RateLimitExceeded(f"{self.title}: не больше {self.max_requests} запросов в минуту")
            self._calls.append(now)
            count = len(self._calls)
        response = self.inner.generate(prompt)
        response.trace.insert(0, TraceStep("Proxy", f"лимит в минуту: {count}/{self.max_requests}"))
        return response


class DailyLimitProxy(ProviderProxy):
    def __init__(self, inner: LLMProvider, usage: UsageCounter):
        super().__init__(inner)
        self.usage = usage

    def generate(self, prompt: str) -> LLMResponse:
        used = self.usage.used(self.name)
        if used >= self.daily_limit:
            raise DailyLimitExceeded(f"{self.title}: дневной лимит исчерпан ({used}/{self.daily_limit})")
        response = self.inner.generate(prompt)
        used = self.usage.add(self.name)
        response.trace.insert(0, TraceStep("Proxy", f"дневной лимит модели: {used}/{self.daily_limit}"))
        return response


REFUSAL = re.compile(
    r"i can(?:no|'|’)t (?:help|assist|comply) with"
    r"|i(?:['’]m| am) (?:not able|unable) to (?:help|assist)"
    r"|не могу (?:с этим |в этом )?помочь|не могу выполнить (?:этот|ваш) запрос",
    re.IGNORECASE,
)


def is_refusal(text: str) -> bool:
    return len(text) < 300 and bool(REFUSAL.search(text))


class CachingProxy(ProviderProxy):
    collection = "cache"

    def __init__(self, inner: LLMProvider, store: Store, ttl_sec: int = 3600, clock=time.time):
        super().__init__(inner)
        self.store = store
        self.ttl_sec = ttl_sec
        self._clock = clock

    def key(self, prompt: str) -> str:
        normalized = " ".join(prompt.lower().split())
        return f"{self.name}:{hashlib.sha256(normalized.encode()).hexdigest()}"

    def generate(self, prompt: str) -> LLMResponse:
        key = self.key(prompt)
        item = self.store.get(self.collection, key)
        if item and self._clock() - item["saved_at"] < self.ttl_sec:
            return LLMResponse(
                text=item["text"], provider=self.name, cached=True,
                trace=[TraceStep("Proxy", "кэш: ответ найден, модель не вызывалась")],
            )
        response = self.inner.generate(prompt)
        if is_refusal(response.text):
            raise ProviderError(f"{self.title}: модель отказалась отвечать")
        if response.text.strip():
            self.store.put(self.collection, key, {"text": response.text, "saved_at": self._clock()})
        response.trace.insert(0, TraceStep("Proxy", "кэш: ответа нет, запрос идёт дальше"))
        return response


PERSONAL_DATA_NOTE = (
    "\n\n(Lumi скрыл персональные данные пометками в квадратных скобках. "
    "Оставь эти пометки в ответе как поля для заполнения и не отказывайся отвечать из-за них.)"
)


class UserAccessProxy:
    def __init__(self, gateway, users, email: str | None, max_prompt_chars: int, hide_personal_data: bool = True):
        self._gateway = gateway
        self._users = users
        self.email = email
        self.max_prompt_chars = max_prompt_chars
        self.checks = build_chain(max_prompt_chars, hide_personal_data)
        self.hide_personal_data = hide_personal_data

    def ask(self, prompt: str) -> GatewayResult:
        user = self._users.get(self.email) if self.email else None
        if user is None:
            raise AccessDenied("Войдите в аккаунт, чтобы задавать вопросы")
        checked = self.checks.handle(PromptRequest(prompt))
        used, limit = self._users.usage(self.email)
        if not self._users.is_admin(self.email) and used >= limit:
            raise AccessDenied(f"Лимит на сегодня исчерпан: {used} из {limit} вопросов")
        text = checked.text + (PERSONAL_DATA_NOTE if checked.found else "")
        result = self._gateway.ask(text, user=self.email)
        if not result.cached:
            used = self._users.add_usage(self.email)
        role = "администратор" if self._users.is_admin(self.email) else f"лимит {used}/{limit}"
        result.trace.insert(0, TraceStep("Proxy", f"доступ разрешён: {user['name']}, {role}"))
        result.trace.insert(1, TraceStep("Chain", self._describe(checked)))
        result.hidden = sum(checked.found.values())
        return result

    def _describe(self, checked: PromptRequest) -> str:
        if not self.hide_personal_data:
            return "проверки пройдены, фильтр персональных данных выключен"
        if not checked.found:
            return "проверки пройдены, персональных данных не найдено"
        hidden = ", ".join(f"{label} ×{count}" for label, count in checked.found.items())
        return f"скрыто перед отправкой модели: {hidden}"

    def __getattr__(self, name):
        return getattr(self._gateway, name)

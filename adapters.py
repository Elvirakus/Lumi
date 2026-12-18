"""Паттерн Adapter: приводит модели разных компаний к одному интерфейсу LLMProvider."""
import os
import time
from abc import ABC, abstractmethod

import httpx

from core import LLMResponse, ModelProfile, ProviderError, TraceStep


def timeout_sec() -> float:
    try:
        return float(os.getenv("MODEL_TIMEOUT_SEC", "20"))
    except ValueError:
        return 20.0


class LLMProvider(ABC):
    profile: ModelProfile

    @property
    def name(self) -> str:
        return self.profile.name

    @property
    def title(self) -> str:
        return self.profile.title

    @property
    def tier(self) -> str:
        return self.profile.tier

    @property
    def daily_limit(self) -> int:
        return self.profile.daily_limit

    @abstractmethod
    def generate(self, prompt: str) -> LLMResponse:
        """Отправить вопрос модели и вернуть ответ в общем формате."""


class OpenAICompatibleAdapter(LLMProvider):
    url = ""

    def __init__(self, profile: ModelProfile, api_key: str, http_client: httpx.Client | None = None):
        if not api_key:
            raise ProviderError(f"{profile.title}: нет ключа {profile.key_name}")
        self.profile = profile
        self._api_key = api_key
        self._http = http_client or httpx.Client(timeout=timeout_sec())

    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._api_key}", "Content-Type": "application/json"}

    def payload(self, prompt: str) -> dict:
        return {"model": self.profile.model, "messages": [{"role": "user", "content": prompt}]}

    def generate(self, prompt: str) -> LLMResponse:
        started = time.perf_counter()
        try:
            reply = self._http.post(self.url, headers=self.headers(), json=self.payload(prompt))
        except httpx.HTTPError as error:
            slow = isinstance(error, httpx.TimeoutException)
            reason = "модель не ответила вовремя" if slow else "нет связи с сервером"
            raise ProviderError(f"{self.title}: {reason}") from error
        if reply.status_code == 401:
            raise ProviderError(f"{self.title}: неверный ключ API")
        if reply.status_code == 404:
            raise ProviderError(f"{self.title}: модель {self.profile.model} не найдена")
        if reply.status_code == 429:
            raise ProviderError(f"{self.title}: сервер сообщил о превышении лимита")
        if reply.status_code >= 400:
            raise ProviderError(f"{self.title}: ошибка сервера {reply.status_code}")
        text = self.parse(reply)
        seconds = time.perf_counter() - started
        step = TraceStep("Adapter", f"{self.profile.company} API → общий формат, {seconds:.1f} с")
        return LLMResponse(text=text, provider=self.name, trace=[step])

    def parse(self, reply: httpx.Response) -> str:
        try:
            return reply.json()["choices"][0]["message"]["content"] or ""
        except (ValueError, KeyError, IndexError, TypeError) as error:
            raise ProviderError(f"{self.title}: непонятный ответ сервера") from error


class GroqAdapter(OpenAICompatibleAdapter):
    url = "https://api.groq.com/openai/v1/chat/completions"


class OpenRouterAdapter(OpenAICompatibleAdapter):
    url = "https://openrouter.ai/api/v1/chat/completions"

    def headers(self) -> dict[str, str]:
        return {**super().headers(), "X-Title": "Lumi"}


class GeminiAdapter(LLMProvider):
    def __init__(self, profile: ModelProfile, api_key: str, client=None):
        if not api_key:
            raise ProviderError(f"{profile.title}: нет ключа {profile.key_name}")
        self.profile = profile
        if client is None:
            from google import genai

            client = genai.Client(api_key=api_key, http_options={"timeout": int(timeout_sec() * 1000)})
        self._client = client

    def generate(self, prompt: str) -> LLMResponse:
        started = time.perf_counter()
        try:
            reply = self._client.models.generate_content(model=self.profile.model, contents=prompt)
        except Exception as error:
            raise ProviderError(f"{self.title}: {_short(error)}") from error
        text = getattr(reply, "text", None)
        if not isinstance(text, str):
            raise ProviderError(f"{self.title}: непонятный ответ сервера")
        seconds = time.perf_counter() - started
        step = TraceStep("Adapter", f"{self.profile.company} API → общий формат, {seconds:.1f} с")
        return LLMResponse(text=text, provider=self.name, trace=[step])


def _short(error: Exception) -> str:
    message = str(error).lower()
    if "api key" in message or "permission" in message or "401" in message or "403" in message:
        return "неверный ключ API"
    if "404" in message or "not found" in message:
        return "модель не найдена"
    if "timeout" in message or "timed out" in message:
        return "модель не ответила вовремя"
    if "429" in message or "quota" in message or "exhausted" in message:
        return "сервер сообщил о превышении лимита"
    return f"ошибка сервера ({type(error).__name__})"


class CohereAdapter(LLMProvider):
    def __init__(self, profile: ModelProfile, api_key: str, client=None):
        if not api_key:
            raise ProviderError(f"{profile.title}: нет ключа {profile.key_name}")
        self.profile = profile
        if client is None:
            import cohere

            client = cohere.ClientV2(api_key=api_key, timeout=timeout_sec())
        self._client = client

    def generate(self, prompt: str) -> LLMResponse:
        started = time.perf_counter()
        try:
            reply = self._client.chat(model=self.profile.model, messages=[{"role": "user", "content": prompt}])
        except Exception as error:
            raise ProviderError(f"{self.title}: {_short(error)}") from error
        try:
            text = reply.message.content[0].text
        except (AttributeError, IndexError, TypeError) as error:
            raise ProviderError(f"{self.title}: непонятный ответ сервера") from error
        seconds = time.perf_counter() - started
        step = TraceStep("Adapter", f"{self.profile.company} API → общий формат, {seconds:.1f} с")
        return LLMResponse(text=text or "", provider=self.name, trace=[step])


class DemoAdapter(LLMProvider):
    @staticmethod
    def dispatch(prompt: str) -> str:
        from strategies import ComplexityStrategy, TaskTypeStrategy

        question = prompt.split("«", 1)[-1].rsplit("»", 1)[0]
        task, model = TaskTypeStrategy().detect(question)
        if task == "общий вопрос" and ComplexityStrategy().level(question) == "сложный":
            return "groq-pro"
        return model

    def __init__(self, profile: ModelProfile, delay: float = 0.3):
        self.profile = profile
        self._delay = delay

    def generate(self, prompt: str) -> LLMResponse:
        time.sleep(self._delay)
        if prompt.startswith("Ты диспетчер"):
            text = self.dispatch(prompt)
        else:
            text = (
                f"Демо-ответ модели {self.title}.\n\n"
                f"Это демо-режим без интернета: Lumi показывает, какую нейросеть он выбрал "
                f"для вопроса «{prompt[:80]}»."
            )
        step = TraceStep("Adapter", f"{self.profile.company} (демо) → общий формат, {self._delay:.1f} с")
        return LLMResponse(text=text, provider=self.name, trace=[step])

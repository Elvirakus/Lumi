import httpx
import pytest

from adapters import (
    CohereAdapter,
    DemoAdapter,
    GeminiAdapter,
    GroqAdapter,
    LLMProvider,
    OpenRouterAdapter,
)
from core import ProviderError
from factory import PROFILES
from tests.conftest import profile

BY_NAME = {p.name: p for p in PROFILES}


def client(status=200, body=None, error=None):
    def handler(request):
        if error:
            raise error
        handler.request = request
        return httpx.Response(status, json=body if body is not None else {})

    return httpx.Client(transport=httpx.MockTransport(handler)), handler


def openai_body(text):
    return {"choices": [{"message": {"content": text}}]}


@pytest.mark.parametrize("adapter_class,name,host", [
    (GroqAdapter, "groq", "api.groq.com"),
    (OpenRouterAdapter, "openrouter", "openrouter.ai"),
])
def test_openai_format_is_converted_to_common_response(adapter_class, name, host):
    http, handler = client(body=openai_body("Привет!"))
    adapter = adapter_class(BY_NAME[name], "secret", http)
    response = adapter.generate("вопрос")
    assert isinstance(adapter, LLMProvider)
    assert response.text == "Привет!"
    assert response.provider == name
    assert handler.request.url.host == host
    assert handler.request.headers["Authorization"] == "Bearer secret"
    assert response.trace[0].pattern == "Adapter"


def test_request_contains_model_and_prompt():
    http, handler = client(body=openai_body("ok"))
    GroqAdapter(BY_NAME["groq-pro"], "k", http).generate("2+2?")
    sent = handler.request.read().decode()
    assert "openai/gpt-oss-120b" in sent and "2+2?" in sent


@pytest.mark.parametrize("status,message", [
    (401, "неверный ключ"), (404, "не найдена"), (429, "превышении лимита"), (500, "ошибка сервера 500"),
])
def test_http_errors_become_provider_error(status, message):
    http, _ = client(status=status)
    with pytest.raises(ProviderError, match=message):
        GroqAdapter(BY_NAME["groq"], "k", http).generate("q")


def test_network_error_becomes_provider_error():
    http, _ = client(error=httpx.ConnectError("down"))
    with pytest.raises(ProviderError, match="нет связи"):
        OpenRouterAdapter(BY_NAME["openrouter"], "k", http).generate("q")


@pytest.mark.parametrize("body", [{}, {"choices": []}, {"choices": [{"message": {}}]}])
def test_unexpected_json_becomes_provider_error(body):
    http, _ = client(body=body)
    with pytest.raises(ProviderError, match="непонятный ответ"):
        GroqAdapter(BY_NAME["groq"], "k", http).generate("q")


def test_missing_key_is_reported():
    with pytest.raises(ProviderError, match="нет ключа GROQ_API_KEY"):
        GroqAdapter(BY_NAME["groq"], "")


class FakeGeminiClient:
    def __init__(self, text=None, error=None):
        self.text, self.error = text, error
        self.models = self

    def generate_content(self, model, contents):
        if self.error:
            raise self.error
        return type("Reply", (), {"text": self.text})()


def test_gemini_adapter():
    adapter = GeminiAdapter(BY_NAME["gemini"], "k", client=FakeGeminiClient("Қайырлы таң"))
    assert adapter.generate("переведи").text == "Қайырлы таң"


@pytest.mark.parametrize("error,message", [
    (RuntimeError("403 PERMISSION_DENIED"), "неверный ключ"),
    (RuntimeError("429 RESOURCE_EXHAUSTED"), "превышении лимита"),
    (RuntimeError("404 not found"), "не найдена"),
])
def test_gemini_errors_are_translated(error, message):
    adapter = GeminiAdapter(BY_NAME["gemini"], "k", client=FakeGeminiClient(error=error))
    with pytest.raises(ProviderError, match=message):
        adapter.generate("q")


def test_gemini_without_text_is_an_error():
    adapter = GeminiAdapter(BY_NAME["gemini"], "k", client=FakeGeminiClient(text=None))
    with pytest.raises(ProviderError, match="непонятный ответ"):
        adapter.generate("q")


class FakeCohereClient:
    def __init__(self, reply=None, error=None):
        self.reply, self.error = reply, error

    def chat(self, model, messages):
        if self.error:
            raise self.error
        return self.reply


def test_cohere_adapter():
    part = type("Part", (), {"text": "Кратко: всё хорошо"})()
    reply = type("Reply", (), {"message": type("Msg", (), {"content": [part]})()})()
    adapter = CohereAdapter(BY_NAME["cohere"], "k", client=FakeCohereClient(reply))
    assert adapter.generate("перескажи").text == "Кратко: всё хорошо"


def test_cohere_unexpected_reply():
    adapter = CohereAdapter(BY_NAME["cohere"], "k", client=FakeCohereClient(reply=object()))
    with pytest.raises(ProviderError, match="непонятный ответ"):
        adapter.generate("q")


def test_demo_adapter_answers_without_network():
    response = DemoAdapter(profile("groq"), delay=0).generate("Привет")
    assert "Демо-ответ" in response.text


def test_demo_dispatcher_picks_model_by_task():
    adapter = DemoAdapter(profile("groq"), delay=0)
    assert adapter.generate("Ты диспетчер … «Переведи на казахский: привет»").text == "gemini"


def test_slow_model_becomes_provider_error():
    http, _ = client(error=httpx.ReadTimeout("slow"))
    with pytest.raises(ProviderError, match="не ответила вовремя"):
        GroqAdapter(BY_NAME["groq"], "k", http).generate("q")


def test_timeout_can_be_configured(monkeypatch):
    from adapters import timeout_sec

    monkeypatch.setenv("MODEL_TIMEOUT_SEC", "7")
    assert timeout_sec() == 7.0
    monkeypatch.setenv("MODEL_TIMEOUT_SEC", "abc")
    assert timeout_sec() == 20.0

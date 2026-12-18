import os

os.environ["LUMI_NO_DOTENV"] = "1"

import pytest

from adapters import LLMProvider
from config import Settings
from core import LLMResponse, ModelProfile, ProviderError, TraceStep
from storage import JsonStore


def profile(name="light", tier="light", daily_limit=100, rpm=100, title=None) -> ModelProfile:
    return ModelProfile(
        name=name, title=title or name.title(), company="Test", model=f"{name}-model",
        key_name="TEST_KEY", tier=tier, strengths="тестовая модель", daily_limit=daily_limit, rpm=rpm,
    )


class FakeModel(LLMProvider):
    def __init__(self, name="light", tier="light", reply="ответ", error: Exception | None = None, **kwargs):
        self.profile = profile(name, tier, **kwargs)
        self.reply = reply
        self.error = error
        self.calls: list[str] = []

    def generate(self, prompt: str) -> LLMResponse:
        self.calls.append(prompt)
        if self.error:
            raise self.error
        text = self.reply(prompt) if callable(self.reply) else self.reply
        return LLMResponse(text=text, provider=self.name, trace=[TraceStep("Adapter", "fake")])


def broken(name="broken", tier="light") -> FakeModel:
    return FakeModel(name, tier, error=ProviderError(f"{name}: сервер недоступен"))


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(
        data_dir=tmp_path, admin_emails=("admin@test.kz",), password_iterations=1000,
        api_keys={key: "test-key" for key in
                  ("GROQ_API_KEY", "GEMINI_API_KEY", "COHERE_API_KEY", "OPENROUTER_API_KEY")},
    )


@pytest.fixture
def store(tmp_path) -> JsonStore:
    return JsonStore(tmp_path / "store")


@pytest.fixture
def system(tmp_path):
    from gateway import LumiSystem

    demo = Settings(demo=True, data_dir=tmp_path / "data", admin_emails=("admin@test.kz",),
                    password_iterations=1000)
    app = LumiSystem(demo)
    for provider in app.providers:
        provider.unwrap()._delay = 0
    return app


@pytest.fixture
def user(system) -> str:
    system.users.register("Тест Пользователь", "user@test.kz", "secret123", "secret123", True)
    return "user@test.kz"


@pytest.fixture
def admin(system) -> str:
    system.users.register("Админ Тест", "admin@test.kz", "secret123", "secret123", True)
    return "admin@test.kz"

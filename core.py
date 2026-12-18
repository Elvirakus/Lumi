"""Общие типы данных, которыми обмениваются части системы."""
from dataclasses import dataclass, field


class ProviderError(Exception):
    """Модель не смогла ответить."""


class LimitExceeded(ProviderError):
    """Запрос не пропущен из-за лимита модели."""


class AccessDenied(Exception):
    """Пользователь не может отправить запрос."""


@dataclass(frozen=True)
class ModelProfile:
    name: str
    title: str
    company: str
    model: str
    key_name: str
    tier: str
    strengths: str
    daily_limit: int
    rpm: int


@dataclass(frozen=True)
class TraceStep:
    pattern: str
    text: str
    ok: bool = True


@dataclass
class LLMResponse:
    text: str
    provider: str
    cached: bool = False
    trace: list[TraceStep] = field(default_factory=list)
    hidden: int = 0


@dataclass
class GatewayResult:
    text: str
    provider: str
    title: str
    strategy: str
    reason: str
    level: str
    seconds: float
    cached: bool
    fallback: bool
    trace: list[TraceStep] = field(default_factory=list)

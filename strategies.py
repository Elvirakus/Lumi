"""Паттерн Strategy: взаимозаменяемые правила выбора модели."""
import re
import threading
from abc import ABC, abstractmethod
from dataclasses import dataclass

from adapters import LLMProvider
from core import ProviderError


@dataclass(frozen=True)
class Route:
    providers: list[LLMProvider]
    reason: str


class RoutingStrategy(ABC):
    title = ""

    @abstractmethod
    def choose(self, providers: list[LLMProvider], prompt: str) -> tuple[LLMProvider, str]:
        """Выбрать модель и объяснить почему."""

    def route(self, providers: list[LLMProvider], prompt: str) -> Route:
        provider, reason = self.choose(providers, prompt)
        return Route([provider], reason)


def find(providers: list[LLMProvider], name: str) -> LLMProvider | None:
    return next((provider for provider in providers if provider.name == name), None)


def first_of_tier(providers: list[LLMProvider], tier: str) -> LLMProvider | None:
    return next((provider for provider in providers if provider.tier == tier), None)


class FixedStrategy(RoutingStrategy):
    title = "Конкретная модель"

    def __init__(self, model_name: str):
        self.model_name = model_name

    def choose(self, providers, prompt):
        provider = find(providers, self.model_name)
        if provider is None:
            provider = providers[0]
            return provider, f"{self.model_name} недоступна, выбрана {provider.title}"
        return provider, f"выбрана вручную: {provider.title}"


class RoundRobinStrategy(RoutingStrategy):
    title = "По очереди"

    def __init__(self):
        self._index = 0
        self._lock = threading.Lock()

    def choose(self, providers, prompt):
        with self._lock:
            provider = providers[self._index % len(providers)]
            self._index += 1
        return provider, f"по очереди: {provider.title}"


class ComplexityStrategy(RoutingStrategy):
    title = "По сложности"
    THRESHOLD = 3
    RULES = (
        (r"напиши\s+(код|функци|программ|скрипт|sql)", 3, "написать код"),
        (r"\bwrite\s+(a\s+|an\s+)?(python\s+|sql\s+)?(function|code|program|script|query)", 3, "write code"),
        (r"\bдокаж|\bprove\b", 3, "доказательство"),
        (r"\bпроанализир|\banaly[sz]e", 3, "анализ"),
        (r"\bкод(а|у|е|ом|ы)?\b|код жаз", 2, "код"),
        (r"\bалгоритм|\balgorithm", 2, "алгоритм"),
        (r"\bсравн|\bcompare\b|салыстыр", 2, "сравнение"),
        (r"\bоптимизир|\boptimi[sz]e", 2, "оптимизация"),
        (r"шаг за шагом|каждый шаг|step by step", 2, "по шагам"),
        (r"\bexplain\b|түсіндір", 2, "объяснение"),
        (r"\bэссе|\bреферат|\bessay", 2, "эссе"),
        (r"\bобъясни", 1, "объясни"),
        (r"\bпочему\b|\bwhy\b", 1, "почему"),
        (r"\bподробн|\bin detail", 1, "подробно"),
        (r"\bплан(а|у|е|ом|ы)?\b", 1, "план"),
        (r"\bреши(ть)?\b|\bsolve\b", 1, "решить"),
        (r"\bsql\b|\bpython\b|\bjavascript\b|\bjava\b", 1, "язык программирования"),
    )
    EASY = r"\bпривет|\bспасибо|\bкак дела|\bчто такое|\bкто такой|\bсколько|сәлем|рахмет|\bhi\b|\bhello\b|\bthanks\b"
    CODE = r"```|\bdef |\bclass |\{|\}|;\s*$|\bimport |\bselect\s.+\bfrom\b"

    def score(self, prompt: str) -> tuple[int, list[str]]:
        text = prompt.lower()
        points, reasons = 0, []
        words = len(text.split())
        if words > 40:
            points += 3
            reasons.append(f"длинный ({words} слов)")
        elif words > 15:
            points += 1
            reasons.append(f"средний ({words} слов)")
        found = [(weight, label) for pattern, weight, label in self.RULES if re.search(pattern, text)]
        if found:
            points += sum(weight for weight, _ in found)
            reasons.append("признаки: " + ", ".join(label for _, label in found[:4]))
        if re.search(self.CODE, prompt, re.IGNORECASE | re.MULTILINE):
            points += 3
            reasons.append("есть код")
        if text.count("?") >= 2:
            points += 1
            reasons.append("несколько вопросов")
        if re.search(self.EASY, text):
            points -= 1
            reasons.append("простой вопрос")
        return points, reasons

    def level(self, prompt: str) -> str:
        return "сложный" if self.score(prompt)[0] >= self.THRESHOLD else "простой"

    def choose(self, providers, prompt):
        points, reasons = self.score(prompt)
        hard = points >= self.THRESHOLD
        provider = first_of_tier(providers, "heavy" if hard else "light") or providers[0]
        level = "сложный" if hard else "простой"
        why = "; ".join(reasons) if reasons else "нет признаков сложности"
        return provider, f"{level} вопрос ({points} балл.: {why}) → {provider.title}"


class TaskTypeStrategy(RoutingStrategy):
    title = "По типу задачи"
    TASKS = (
        ("перевод", r"\bпереве|\bперевод|на казахск|на английск|\btranslat|қазақ", "gemini"),
        ("пересказ или деловой текст",
         r"\bперескаж|\bкратко\b|\bсократи|\bрезюме\b|\bписьм|\bконспект|\bsummar|главное из", "cohere"),
        ("математика", r"\bуравнени|\bвычисли|\bпосчитай|\bинтеграл|\bпроизводн|\bзадач[ауи]\b|\bmath", "qwen"),
        ("код",
         r"\bкод(а|у|е|ом|ы)?\b|\bpython\b|\bошибк|\bsql\b|\bjavascript\b|\bфункци|\bбаг(а|и|ов)?\b"
         r"|\bпрограмм|```", "groq-pro"),
        ("творчество", r"\bстих(и|а|ов|отворени\w*)?\b|\bсказк|\bрассказ\b|\bпридумай|\bсочини|\bслоган", "gemini"),
    )
    KAZAKH_LETTERS = frozenset("әғқңөұүһі")

    def detect(self, prompt: str) -> tuple[str, str]:
        text = prompt.lower()
        if self.KAZAKH_LETTERS & set(text):
            return "текст на казахском", "gemini"
        for task, pattern, model in self.TASKS:
            if re.search(pattern, text):
                return task, model
        return "общий вопрос", "groq"

    def choose(self, providers, prompt):
        task, target = self.detect(prompt)
        provider = find(providers, target) or providers[0]
        note = "" if provider.name == target else f" ({target} недоступна)"
        return provider, f"тип задачи: {task} → {provider.title}{note}"


class QuotaAwareStrategy(RoutingStrategy):
    title = "Бережём лимиты"

    def __init__(self, usage):
        self.usage = usage

    def left(self, provider) -> int:
        return max(provider.daily_limit - self.usage.used(provider.name), 0)

    def share(self, provider) -> float:
        return self.left(provider) / provider.daily_limit if provider.daily_limit > 0 else 0.0

    def choose(self, providers, prompt):
        provider = max(providers, key=self.share)
        return provider, f"больше всего осталось лимита: {provider.title} ({self.share(provider):.0%})"


class FastestStrategy(RoutingStrategy):
    title = "Самая быстрая"

    def __init__(self, stats):
        self.stats = stats

    def choose(self, providers, prompt):
        untested = [provider for provider in providers if self.stats.avg_time(provider.name) is None]
        if untested:
            provider = untested[0]
            return provider, f"скорость {provider.title} ещё не измерена, пробуем её"
        provider = min(providers, key=lambda item: self.stats.avg_time(item.name))
        return provider, f"самое быстрое среднее время: {provider.title} ({self.stats.avg_time(provider.name):.1f} с)"


class SmartStrategy(RoutingStrategy):
    title = "Умная (ИИ-диспетчер)"

    def __init__(self):
        self.backup = ComplexityStrategy()

    def question(self, providers, prompt: str) -> str:
        profiles = "\n".join(f"- {p.name}: {p.profile.strengths}" for p in providers)
        names = ", ".join(p.name for p in providers)
        return (
            "Ты диспетчер запросов. Выбери модель, которая лучше всего ответит на вопрос, "
            "и не трать мощные модели на простые вопросы.\n"
            f"Модели:\n{profiles}\n\n"
            f"Вопрос пользователя: «{prompt[:1000]}»\n\n"
            f"Ответь только одним названием из списка: {names}"
        )

    def choose(self, providers, prompt):
        dispatcher = first_of_tier(providers, "light") or providers[0]
        try:
            answer = dispatcher.generate(self.question(providers, prompt)).text.strip().lower()
        except ProviderError:
            provider, reason = self.backup.choose(providers, prompt)
            return provider, f"диспетчер недоступен, запасное правило: {reason}"
        for name in sorted((p.name for p in providers), key=len, reverse=True):
            if name in answer:
                provider = find(providers, name)
                return provider, f"диспетчер {dispatcher.title} выбрал {provider.title}"
        provider, reason = self.backup.choose(providers, prompt)
        return provider, f"диспетчер ответил непонятно, запасное правило: {reason}"


class FallbackStrategy(RoutingStrategy):
    def __init__(self, main: RoutingStrategy):
        self.main = main
        self.title = f"{main.title} + запасные модели"

    def choose(self, providers, prompt):
        return self.main.choose(providers, prompt)

    def route(self, providers, prompt) -> Route:
        first, reason = self.main.choose(providers, prompt)
        rest = sorted((p for p in providers if p is not first), key=lambda p: p.tier != "light")
        return Route([first, *rest], reason)

"""Chain of Responsibility: проверки вопроса и скрытие персональных данных до отправки модели"""
import re
from abc import ABC, abstractmethod
from collections import Counter
from dataclasses import dataclass, field

from core import AccessDenied


@dataclass
class PromptRequest:
    text: str
    found: Counter = field(default_factory=Counter)


class PromptFilter(ABC):
    def __init__(self):
        self._next: PromptFilter | None = None

    def then(self, handler: "PromptFilter") -> "PromptFilter":
        self._next = handler
        return handler

    def handle(self, request: PromptRequest) -> PromptRequest:
        request = self.process(request)
        return self._next.handle(request) if self._next else request

    @abstractmethod
    def process(self, request: PromptRequest) -> PromptRequest: ...


class EmptyFilter(PromptFilter):
    def process(self, request):
        if not request.text.strip():
            raise AccessDenied("Вопрос пустой")
        return request


class LengthFilter(PromptFilter):
    def __init__(self, max_chars: int):
        super().__init__()
        self.max_chars = max_chars

    def process(self, request):
        if len(request.text) > self.max_chars:
            raise AccessDenied(f"Вопрос слишком длинный: максимум {self.max_chars} символов")
        return request


def luhn_ok(digits: str) -> bool:
    total = 0
    for index, char in enumerate(reversed(digits)):
        value = int(char)
        if index % 2:
            value = value * 2 - 9 if value > 4 else value * 2
        total += value
    return total % 10 == 0


def iin_ok(digits: str) -> bool:
    if len(digits) != 12 or not 1 <= int(digits[2:4]) <= 12 or not 1 <= int(digits[4:6]) <= 31:
        return False
    numbers = [int(c) for c in digits]
    check = sum(n * w for n, w in zip(numbers[:11], range(1, 12), strict=True)) % 11
    if check == 10:
        check = sum(n * w for n, w in zip(numbers[:11], [3, 4, 5, 6, 7, 8, 9, 10, 11, 1, 2], strict=True)) % 11
    return check != 10 and check == numbers[11]


def birth_date_ok(digits: str) -> bool:
    return len(digits) == 12 and 1 <= int(digits[2:4]) <= 12 and 1 <= int(digits[4:6]) <= 31


IIN_WORD = re.compile(r"(?:иин|iin|жсн)[\s:№#=-]*$", re.IGNORECASE)


class PersonalDataFilter(PromptFilter):
    RULES = [
        ("карта", "[номер карты скрыт]", re.compile(r"(?<!\d)\d(?:[ -]?\d){12,18}(?!\d)"),
         lambda d, before: 13 <= len(d) <= 19 and luhn_ok(d)),
        ("ИИН", "[ИИН скрыт]", re.compile(r"(?<!\d)\d(?:[ -]?\d){11}(?!\d)"),
         lambda d, before: birth_date_ok(d) or bool(IIN_WORD.search(before))),
        ("телефон", "[телефон скрыт]",
         re.compile(r"(?<![\d+])(?:\+7|8)[\s(-]*7\d{2}[\s)-]*\d{3}[\s-]*\d{2}[\s-]*\d{2}(?!\d)"), None),
        ("почта", "[почта скрыта]", re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"), None),
    ]

    def process(self, request):
        text = request.text
        for label, mask, pattern, valid in self.RULES:
            def hide(match, label=label, mask=mask, valid=valid):
                before = match.string[max(0, match.start() - 20):match.start()]
                if valid and not valid(re.sub(r"\D", "", match.group()), before):
                    return match.group()
                request.found[label] += 1
                return mask
            text = pattern.sub(hide, text)
        request.text = text
        return request


def build_chain(max_chars: int, hide_personal_data: bool = True) -> PromptFilter:
    first = EmptyFilter()
    last = first.then(LengthFilter(max_chars))
    if hide_personal_data:
        last.then(PersonalDataFilter())
    return first

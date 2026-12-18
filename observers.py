"""Паттерн Observer: шлюз сообщает о событиях, подписчики их обрабатывают."""
from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
from datetime import datetime
from enum import Enum

from storage import Store


class EventType(Enum):
    ANSWER = "ответ модели"
    CACHE_HIT = "ответ из кэша"
    LIMIT = "отказ по лимиту"
    ERROR = "ошибка модели"
    FALLBACK = "переход на запасную"
    FAILED = "все модели недоступны"


@dataclass(frozen=True)
class GatewayEvent:
    type: EventType
    model: str = ""
    user: str = ""
    seconds: float = 0.0
    level: str = ""
    tier: str = ""
    detail: str = ""
    at: str = field(default_factory=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))


class Observer(ABC):
    @abstractmethod
    def update(self, event: GatewayEvent) -> None:
        """Обработать событие шлюза."""


class Subject:
    def __init__(self):
        self._observers: list[Observer] = []

    def attach(self, observer: Observer) -> None:
        if observer not in self._observers:
            self._observers.append(observer)

    def detach(self, observer: Observer) -> None:
        self._observers.remove(observer)

    @property
    def observers(self) -> list[Observer]:
        return list(self._observers)

    def notify(self, event: GatewayEvent) -> None:
        for observer in self._observers:
            observer.update(event)


def empty_stats() -> dict:
    return {
        "models": {},
        "levels": {"простой": 0, "сложный": 0},
        "tiers": {"light": 0, "heavy": 0},
        "fallbacks": 0,
        "failed": 0,
    }


def empty_model() -> dict:
    return {"answers": 0, "cache_hits": 0, "errors": 0, "limit_refusals": 0, "total_time": 0.0, "timed": 0}


class StatsObserver(Observer):
    collection, key = "stats", "gateway"

    def __init__(self, store: Store):
        self.store = store

    def update(self, event: GatewayEvent) -> None:
        self.store.update(self.collection, self.key, lambda data: self.apply(data, event), empty_stats())

    @staticmethod
    def apply(data: dict, event: GatewayEvent) -> dict:
        if event.type is EventType.FALLBACK:
            data["fallbacks"] += 1
            return data
        if event.type is EventType.FAILED:
            data["failed"] += 1
            return data
        model = data["models"].setdefault(event.model, empty_model())
        if event.type is EventType.LIMIT:
            model["limit_refusals"] += 1
        elif event.type is EventType.ERROR:
            model["errors"] += 1
        else:
            model["answers"] += 1
            data["levels"][event.level] = data["levels"].get(event.level, 0) + 1
            if event.type is EventType.CACHE_HIT:
                model["cache_hits"] += 1
            else:
                model["total_time"] += event.seconds
                model["timed"] += 1
                data["tiers"][event.tier] = data["tiers"].get(event.tier, 0) + 1
        return data

    def snapshot(self) -> dict:
        return self.store.get(self.collection, self.key, empty_stats())

    def avg_time(self, model: str) -> float | None:
        item = self.snapshot()["models"].get(model)
        if not item or not item["timed"]:
            return None
        return item["total_time"] / item["timed"]

    def summary(self) -> dict:
        data = self.snapshot()
        answers = sum(m["answers"] for m in data["models"].values())
        cached = sum(m["cache_hits"] for m in data["models"].values())
        real = sum(data["tiers"].values())
        return {
            "answers": answers,
            "cache_share": cached / answers if answers else 0.0,
            "light_share": data["tiers"].get("light", 0) / real if real else 0.0,
            "fallbacks": data["fallbacks"],
            "failed": data["failed"],
        }

    def reset(self) -> None:
        self.store.put(self.collection, self.key, empty_stats())


class AuditLogObserver(Observer):
    collection, key = "audit", "log"

    def __init__(self, store: Store, size: int = 300):
        self.store = store
        self.size = size

    def update(self, event: GatewayEvent) -> None:
        entry = {**asdict(event), "type": event.type.value}

        def change(log):
            log.append(entry)
            return log[-self.size:]

        self.store.update(self.collection, self.key, change, [])

    def entries(self) -> list[dict]:
        return list(reversed(self.store.get(self.collection, self.key, [])))

    def clear(self) -> None:
        self.store.put(self.collection, self.key, [])

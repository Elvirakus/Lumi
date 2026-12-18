from observers import AuditLogObserver, EventType, GatewayEvent, Observer, StatsObserver, Subject


class Recorder(Observer):
    def __init__(self):
        self.events = []

    def update(self, event):
        self.events.append(event)


def test_subject_notifies_all_attached_observers():
    subject, first, second = Subject(), Recorder(), Recorder()
    subject.attach(first)
    subject.attach(second)
    subject.attach(first)
    subject.notify(GatewayEvent(EventType.ANSWER, "groq"))
    assert len(first.events) == len(second.events) == 1
    subject.detach(second)
    subject.notify(GatewayEvent(EventType.ERROR, "groq"))
    assert len(first.events) == 2 and len(second.events) == 1


def test_stats_observer_counts_events(store):
    stats = StatsObserver(store)
    stats.update(GatewayEvent(EventType.ANSWER, "groq", seconds=1.0, level="простой", tier="light"))
    stats.update(GatewayEvent(EventType.ANSWER, "groq-pro", seconds=3.0, level="сложный", tier="heavy"))
    stats.update(GatewayEvent(EventType.CACHE_HIT, "groq", level="простой", tier="light"))
    stats.update(GatewayEvent(EventType.LIMIT, "cohere"))
    stats.update(GatewayEvent(EventType.ERROR, "cohere"))
    stats.update(GatewayEvent(EventType.FALLBACK, "groq"))
    summary = stats.summary()
    assert summary["answers"] == 3
    assert round(summary["cache_share"], 2) == 0.33
    assert summary["light_share"] == 0.5
    assert summary["fallbacks"] == 1
    model = stats.snapshot()["models"]["cohere"]
    assert (model["errors"], model["limit_refusals"]) == (1, 1)
    assert stats.avg_time("groq") == 1.0 and stats.avg_time("cohere") is None


def test_stats_reset(store):
    stats = StatsObserver(store)
    stats.update(GatewayEvent(EventType.ANSWER, "groq", seconds=1, level="простой", tier="light"))
    stats.reset()
    assert stats.summary()["answers"] == 0


def test_audit_log_keeps_latest_entries_without_prompts(store):
    audit = AuditLogObserver(store, size=3)
    for index in range(5):
        audit.update(GatewayEvent(EventType.ANSWER, f"m{index}", user="u@test.kz"))
    entries = audit.entries()
    assert [e["model"] for e in entries] == ["m4", "m3", "m2"]
    assert entries[0]["type"] == "ответ модели"
    assert "prompt" not in entries[0]
    audit.clear()
    assert audit.entries() == []

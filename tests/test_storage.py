import os
import threading

import pytest

from storage import JsonStore, PostgresStore

DATABASE_URL = os.getenv("LUMI_TEST_DATABASE_URL")


@pytest.fixture(params=["json", "postgres"])
def any_store(request, tmp_path):
    if request.param == "json":
        return JsonStore(tmp_path)
    if not DATABASE_URL:
        pytest.skip("нет тестовой базы PostgreSQL (LUMI_TEST_DATABASE_URL)")
    store = PostgresStore(DATABASE_URL)
    for collection in ("users", "counters", "things"):
        store.clear(collection)
    return store


def test_put_get_delete(any_store):
    assert any_store.get("users", "a", {"x": 1}) == {"x": 1}
    any_store.put("users", "a", {"name": "Эльвира"})
    assert any_store.get("users", "a") == {"name": "Эльвира"}
    assert any_store.items("users") == {"a": {"name": "Эльвира"}}
    any_store.delete("users", "a")
    assert any_store.get("users", "a") is None


def test_default_is_not_shared(any_store):
    first = any_store.get("things", "x", [])
    first.append(1)
    assert any_store.get("things", "x", []) == []


def test_update_is_atomic(any_store):
    def add():
        for _ in range(20):
            any_store.update("counters", "n", lambda value: value + 1, 0)

    threads = [threading.Thread(target=add) for _ in range(5)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert any_store.get("counters", "n") == 100


def test_clear(any_store):
    any_store.put("things", "a", 1)
    any_store.put("things", "b", 2)
    any_store.clear("things")
    assert any_store.items("things") == {}


def test_json_store_survives_broken_file(tmp_path):
    (tmp_path / "users.json").write_text("{broken", encoding="utf-8")
    assert JsonStore(tmp_path).items("users") == {}

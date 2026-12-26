"""Хранилище данных: файлы JSON на компьютере или PostgreSQL в облаке."""
import copy
import json
import os
import tempfile
import threading
import time
from abc import ABC, abstractmethod
from collections.abc import Callable
from pathlib import Path
from typing import Any


class Store(ABC):
    kind = ""

    @abstractmethod
    def get(self, collection: str, key: str, default: Any = None) -> Any:
        """Прочитать документ."""

    @abstractmethod
    def put(self, collection: str, key: str, value: Any) -> None:
        """Записать документ."""

    @abstractmethod
    def delete(self, collection: str, key: str) -> None:
        """Удалить документ."""

    @abstractmethod
    def items(self, collection: str) -> dict[str, Any]:
        """Все документы коллекции."""

    @abstractmethod
    def update(self, collection: str, key: str, change: Callable[[Any], Any], default: Any = None) -> Any:
        """Прочитать, изменить и записать документ одной операцией."""

    @abstractmethod
    def clear(self, collection: str) -> None:
        """Удалить все документы коллекции."""


class JsonStore(Store):
    kind = "файлы JSON"

    def __init__(self, folder: Path):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()

    def _path(self, collection: str) -> Path:
        return self.folder / f"{collection}.json"

    def _load(self, collection: str) -> dict[str, Any]:
        path = self._path(collection)
        if not path.exists():
            return {}
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return {}

    def _save(self, collection: str, data: dict[str, Any]) -> None:
        fd, temp = tempfile.mkstemp(dir=self.folder, suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            json.dump(data, file, ensure_ascii=False, indent=1)
        for attempt in range(10):
            try:
                os.replace(temp, self._path(collection))
                return
            except PermissionError:
                if attempt == 9:
                    os.remove(temp)
                    raise
                time.sleep(0.1)

    def get(self, collection, key, default=None):
        with self._lock:
            value = self._load(collection).get(key)
        return copy.deepcopy(default) if value is None else value

    def put(self, collection, key, value):
        with self._lock:
            data = self._load(collection)
            data[key] = value
            self._save(collection, data)

    def delete(self, collection, key):
        with self._lock:
            data = self._load(collection)
            if data.pop(key, None) is not None:
                self._save(collection, data)

    def items(self, collection):
        with self._lock:
            return self._load(collection)

    def update(self, collection, key, change, default=None):
        with self._lock:
            data = self._load(collection)
            current = data.get(key)
            value = change(copy.deepcopy(default) if current is None else current)
            data[key] = value
            self._save(collection, data)
            return value

    def clear(self, collection):
        with self._lock:
            self._save(collection, {})


SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    collection TEXT NOT NULL,
    key TEXT NOT NULL,
    value JSONB NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (collection, key)
)
"""


class PostgresStore(Store):
    kind = "PostgreSQL"

    def __init__(self, url: str):
        import psycopg
        from psycopg.types.json import Jsonb

        self._pg, self._json = psycopg, Jsonb
        self._url = url
        self._lock = threading.RLock()
        self._conn = None
        self._run(lambda cur: cur.execute(SCHEMA))

    def _connection(self):
        if self._conn is None or self._conn.closed:
            self._conn = self._pg.connect(self._url, connect_timeout=10)
        return self._conn

    def _run(self, action):
        with self._lock:
            for attempt in (1, 2):
                try:
                    conn = self._connection()
                    with conn.transaction(), conn.cursor() as cur:
                        return action(cur)
                except self._pg.OperationalError:
                    self._conn = None
                    if attempt == 2:
                        raise

    def get(self, collection, key, default=None):
        row = self._run(lambda cur: cur.execute(
            "SELECT value FROM documents WHERE collection = %s AND key = %s", (collection, key)).fetchone())
        return copy.deepcopy(default) if row is None else row[0]

    def put(self, collection, key, value):
        self._run(lambda cur: cur.execute(
            "INSERT INTO documents (collection, key, value) VALUES (%s, %s, %s) "
            "ON CONFLICT (collection, key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()",
            (collection, key, self._json(value))))

    def delete(self, collection, key):
        self._run(lambda cur: cur.execute(
            "DELETE FROM documents WHERE collection = %s AND key = %s", (collection, key)))

    def items(self, collection):
        rows = self._run(lambda cur: cur.execute(
            "SELECT key, value FROM documents WHERE collection = %s ORDER BY key", (collection,)).fetchall())
        return {key: value for key, value in rows}

    def update(self, collection, key, change, default=None):
        def action(cur):
            if default is not None:
                cur.execute(
                    "INSERT INTO documents (collection, key, value) VALUES (%s, %s, %s) "
                    "ON CONFLICT (collection, key) DO NOTHING",
                    (collection, key, self._json(default)))
            row = cur.execute(
                "SELECT value FROM documents WHERE collection = %s AND key = %s FOR UPDATE",
                (collection, key)).fetchone()
            current = copy.deepcopy(default) if row is None or row[0] is None else row[0]
            value = change(current)
            cur.execute(
                "INSERT INTO documents (collection, key, value) VALUES (%s, %s, %s) "
                "ON CONFLICT (collection, key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()",
                (collection, key, self._json(value)))
            return value

        return self._run(action)

    def clear(self, collection):
        self._run(lambda cur: cur.execute("DELETE FROM documents WHERE collection = %s", (collection,)))


def open_store(settings) -> Store:
    if settings.database_url:
        return PostgresStore(settings.database_url)
    return JsonStore(settings.data_dir)

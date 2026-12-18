"""Аккаунты: пароли, регистрация и вход, роли, личный лимит и чаты."""
import hashlib
import hmac
import math
import re
import secrets
import time
from datetime import date, datetime

from storage import Store


class PasswordHasher:
    algorithm = "pbkdf2_sha256"

    def __init__(self, iterations: int = 600_000):
        self.iterations = iterations

    def hash(self, password: str) -> str:
        salt = secrets.token_hex(16)
        digest = self._digest(password, salt, self.iterations)
        return f"{self.algorithm}${self.iterations}${salt}${digest}"

    def verify(self, password: str, stored: str) -> bool:
        try:
            algorithm, iterations, salt, digest = stored.split("$")
        except ValueError:
            return False
        if algorithm != self.algorithm:
            return False
        return hmac.compare_digest(self._digest(password, salt, int(iterations)), digest)

    @staticmethod
    def _digest(password: str, salt: str, iterations: int) -> str:
        return hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), iterations).hex()


EMAIL = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")


class AuthError(Exception):
    """Ошибка регистрации или входа, понятная пользователю."""


class UserService:
    collection = "users"
    settings_collection, settings_key = "settings", "admin"

    def __init__(self, store: Store, settings, hasher: PasswordHasher | None = None, clock=time.time):
        self.store = store
        self.settings = settings
        self.hasher = hasher or PasswordHasher(settings.password_iterations)
        self._clock = clock

    @staticmethod
    def normalize(email: str) -> str:
        return email.strip().lower()

    def get(self, email: str) -> dict | None:
        return self.store.get(self.collection, self.normalize(email))

    def all(self) -> dict[str, dict]:
        return self.store.items(self.collection)

    def is_admin(self, email: str) -> bool:
        return self.normalize(email) in self.settings.admin_emails

    @staticmethod
    def check_password_rules(password: str) -> None:
        if len(password) < 8:
            raise AuthError("Пароль должен быть не короче 8 символов")
        if len(password) > 128:
            raise AuthError("Пароль слишком длинный")
        if not re.search(r"[A-Za-zА-Яа-яЁё]", password) or not re.search(r"\d", password):
            raise AuthError("Пароль должен содержать буквы и цифры")

    def register(self, name: str, email: str, password: str, repeat: str, consent: bool) -> dict:
        name, email = " ".join(name.split()), self.normalize(email)
        if not 2 <= len(name) <= 60:
            raise AuthError("Укажите имя и фамилию (от 2 до 60 символов)")
        if not EMAIL.match(email) or len(email) > 254:
            raise AuthError("Введите корректную электронную почту")
        self.check_password_rules(password)
        if password != repeat:
            raise AuthError("Пароли не совпадают")
        if not consent:
            raise AuthError("Нужно согласие на обработку персональных данных")
        if self.get(email):
            raise AuthError("Аккаунт с этой почтой уже существует")
        user = {
            "name": name, "email": email, "password": self.hasher.hash(password), "provider": "password",
            "created_at": self._now(), "consent_at": self._now(),
            "failed_attempts": 0, "locked_until": 0, "usage": {"date": "", "count": 0},
        }
        self.store.put(self.collection, email, user)
        return user

    def ensure_external(self, email: str, name: str, provider: str) -> dict:
        email = self.normalize(email)
        user = self.get(email)
        if user is None:
            user = {
                "name": name or email.split("@")[0], "email": email, "password": "", "provider": provider,
                "created_at": self._now(), "consent_at": self._now(),
                "failed_attempts": 0, "locked_until": 0, "usage": {"date": "", "count": 0},
            }
            self.store.put(self.collection, email, user)
        return user

    def login(self, email: str, password: str) -> dict:
        email = self.normalize(email)
        user = self.get(email)
        failure = AuthError("Неверная почта или пароль")
        if user is None or not user["password"]:
            raise failure
        now = self._clock()
        if user["locked_until"] > now:
            minutes = math.ceil((user["locked_until"] - now) / 60)
            raise AuthError(f"Слишком много попыток. Попробуйте через {minutes} мин.")
        if not self.hasher.verify(password, user["password"]):
            self._register_failure(email)
            raise failure
        self.store.update(self.collection, email, lambda u: {**u, "failed_attempts": 0, "locked_until": 0})
        return self.get(email)

    def _register_failure(self, email: str) -> None:
        def change(user):
            user["failed_attempts"] += 1
            if user["failed_attempts"] >= self.settings.login_attempts:
                user["failed_attempts"] = 0
                user["locked_until"] = self._clock() + self.settings.lockout_minutes * 60
            return user

        self.store.update(self.collection, email, change)

    def daily_limit(self) -> int:
        saved = self.store.get(self.settings_collection, self.settings_key, {})
        return saved.get("user_daily_limit", self.settings.user_daily_limit)

    def usage(self, email: str) -> tuple[int, int]:
        user = self.get(email) or {}
        usage = user.get("usage", {})
        used = usage.get("count", 0) if usage.get("date") == date.today().isoformat() else 0
        return used, self.daily_limit()

    def add_usage(self, email: str) -> int:
        today = date.today().isoformat()

        def change(user):
            usage = user.get("usage", {})
            count = usage.get("count", 0) if usage.get("date") == today else 0
            user["usage"] = {"date": today, "count": count + 1}
            return user

        return self.store.update(self.collection, self.normalize(email), change)["usage"]["count"]

    def reset_usage(self, email: str) -> None:
        self.store.update(self.collection, self.normalize(email), lambda u: {**u, "usage": {"date": "", "count": 0}})

    def unlock(self, email: str) -> None:
        reset = {"failed_attempts": 0, "locked_until": 0}
        self.store.update(self.collection, self.normalize(email), lambda user: {**user, **reset})

    def delete(self, email: str) -> None:
        self.store.delete(self.collection, self.normalize(email))

    def is_locked(self, user: dict) -> bool:
        return user.get("locked_until", 0) > self._clock()

    def _now(self) -> str:
        return datetime.fromtimestamp(self._clock()).strftime("%Y-%m-%d %H:%M")


class ChatService:
    collection = "chats"
    max_chats = 50

    def __init__(self, store: Store):
        self.store = store

    def list(self, email: str) -> list[dict]:
        return self.store.get(self.collection, email, [])

    def get(self, email: str, chat_id: str) -> dict | None:
        return next((chat for chat in self.list(email) if chat["id"] == chat_id), None)

    def create(self, email: str) -> dict:
        chat = {"id": secrets.token_hex(6), "title": "Новый чат", "created": self._now(), "messages": []}

        def change(chats):
            kept = [chat, *chats]
            while len(kept) > self.max_chats:
                oldest = next((c for c in reversed(kept) if not c.get("pinned")), kept[-1])
                kept.remove(oldest)
            return kept

        self.store.update(self.collection, email, change, [])
        return chat

    def add_message(self, email: str, chat_id: str, role: str, content: str, meta: dict | None = None) -> None:
        def change(chats):
            for chat in chats:
                if chat["id"] == chat_id:
                    chat["messages"].append({"role": role, "content": content, "meta": meta or {}})
                    chat["updated"] = self._now()
                    if role == "user" and chat["title"] == "Новый чат":
                        chat["title"] = content[:40] + ("…" if len(content) > 40 else "")
                    return [chat, *[c for c in chats if c is not chat]]
            return chats

        self.store.update(self.collection, email, change, [])

    def pin(self, email: str, chat_id: str, pinned: bool = True) -> None:
        def change(chats):
            for chat in chats:
                if chat["id"] == chat_id:
                    chat["pinned"] = bool(pinned)
            return chats

        self.store.update(self.collection, email, change, [])

    def search(self, email: str, query: str) -> "list[dict]":
        query = query.strip().lower()
        if not query:
            return self.list(email)
        return [chat for chat in self.list(email)
                if query in chat["title"].lower()
                or any(query in message["content"].lower() for message in chat["messages"])]

    def delete(self, email: str, chat_id: str) -> None:
        self.store.update(self.collection, email, lambda chats: [c for c in chats if c["id"] != chat_id], [])

    @staticmethod
    def _now() -> str:
        return datetime.now().strftime("%Y-%m-%d %H:%M")


class SessionService:
    collection = "sessions"

    def __init__(self, store: Store, days: int = 7, clock=time.time):
        self.store = store
        self.days = days
        self._clock = clock

    def create(self, email: str) -> str:
        token = secrets.token_urlsafe(32)
        expires = self._clock() + self.days * 24 * 3600
        self.store.put(self.collection, self._key(token), {"email": email, "expires": expires})
        return token

    def resolve(self, token: str) -> str | None:
        if not token:
            return None
        session = self.store.get(self.collection, self._key(token))
        if session is None or session["expires"] < self._clock():
            return None
        return session["email"]

    def revoke(self, token: str) -> None:
        if token:
            self.store.delete(self.collection, self._key(token))

    @staticmethod
    def _key(token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()

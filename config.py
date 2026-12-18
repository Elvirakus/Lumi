"""Настройки приложения: переменные окружения, файл .env и секреты хостинга."""
import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent


def _int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, default))
    except ValueError:
        return default


def _list(name: str) -> tuple[str, ...]:
    raw = os.getenv(name, "")
    return tuple(item.strip().lower() for item in raw.split(",") if item.strip())


@dataclass(frozen=True)
class Settings:
    demo: bool = False
    database_url: str = ""
    data_dir: Path = ROOT / "data"
    admin_emails: tuple[str, ...] = ()
    user_daily_limit: int = 50
    max_prompt_chars: int = 4000
    cache_ttl_minutes: int = 60
    session_timeout_minutes: int = 30
    remember_days: int = 7
    login_attempts: int = 5
    lockout_minutes: int = 15
    password_iterations: int = 600_000
    api_keys: dict[str, str] = field(default_factory=dict)
    overrides: dict[str, str] = field(default_factory=dict)

    def api_key(self, key_name: str) -> str:
        return self.api_keys.get(key_name, "")

    def override(self, name: str, default: int | str) -> int | str:
        value = self.overrides.get(name)
        if value is None:
            return default
        if isinstance(default, int):
            try:
                return int(value)
            except ValueError:
                return default
        return value


KEY_NAMES = ("GROQ_API_KEY", "GEMINI_API_KEY", "COHERE_API_KEY", "OPENROUTER_API_KEY")


def _load_streamlit_secrets() -> None:
    try:
        import streamlit as st

        secrets = dict(st.secrets)
    except Exception:
        return
    for name, value in secrets.items():
        if isinstance(value, (str, int, float)) and not isinstance(value, bool):
            os.environ.setdefault(name, str(value))


def load_settings() -> Settings:
    if not os.getenv("LUMI_NO_DOTENV"):
        load_dotenv(ROOT / ".env", override=False)
        _load_streamlit_secrets()
    demo = os.getenv("LUMI_DEMO", "").lower() in ("1", "true", "yes")
    data_dir = Path(os.getenv("LUMI_DATA_DIR") or ROOT / ("data_demo" if demo else "data"))
    overrides = {
        name: value for name, value in os.environ.items()
        if name.endswith(("_MODEL", "_DAILY_LIMIT", "_RPM")) and value.strip()
    }
    return Settings(
        demo=demo,
        database_url=os.getenv("DATABASE_URL", "").strip(),
        data_dir=data_dir,
        admin_emails=_list("ADMIN_EMAILS"),
        user_daily_limit=_int("USER_DAILY_LIMIT", 50),
        max_prompt_chars=_int("MAX_PROMPT_CHARS", 4000),
        cache_ttl_minutes=_int("CACHE_TTL_MIN", 60),
        session_timeout_minutes=_int("SESSION_TIMEOUT_MIN", 30),
        remember_days=_int("REMEMBER_DAYS", 7),
        password_iterations=_int("PASSWORD_ITERATIONS", 600_000),
        api_keys={name: os.getenv(name, "").strip() for name in KEY_NAMES},
        overrides=overrides,
    )

"""Проверка установки: python check_setup.py [--online]"""
import importlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

OK, FAIL, INFO = "[OK]  ", "[!!]  ", "[--]  "
LIBRARIES = ("streamlit", "httpx", "google.genai", "cohere", "dotenv", "pandas", "authlib")


def main() -> int:
    problems = 0
    version = sys.version_info
    if version >= (3, 10):
        print(OK, f"Python {version.major}.{version.minor}")
    else:
        print(FAIL, "нужен Python 3.10 или новее")
        problems += 1
    for library in LIBRARIES:
        try:
            importlib.import_module(library)
            print(OK, f"библиотека {library}")
        except ImportError:
            print(FAIL, f"нет библиотеки {library}: python -m pip install -r requirements.txt")
            problems += 1
    try:
        importlib.import_module("psycopg")
        print(OK, "библиотека psycopg")
    except ImportError:
        print(INFO, "нет библиотеки psycopg: нужна только для PostgreSQL (DATABASE_URL)")
    if problems:
        return 1

    from gateway import LumiSystem

    try:
        app = LumiSystem()
    except Exception as error:
        print(FAIL, f"хранилище недоступно: {type(error).__name__} — проверьте DATABASE_URL")
        return 1
    print(OK, f"хранилище: {app.store.kind}")
    print(INFO if app.settings.demo else OK, "демо-режим" if app.settings.demo else "рабочий режим")
    for provider in app.providers:
        print(OK, f"модель {provider.title}: {provider.profile.model}")
    for profile, reason in app.missing:
        print(INFO, f"модель {profile.title} не подключена: {reason}")
    if not app.providers:
        print(FAIL, "ни одна модель не подключена: заполните .env (см. .env.example)")
        return 1
    print(OK if app.settings.admin_emails else INFO,
          f"администраторы: {', '.join(app.settings.admin_emails) or 'не заданы (ADMIN_EMAILS)'}")
    if "--online" in sys.argv:
        for provider in app.providers:
            try:
                provider.unwrap().generate("Ответь одним словом: привет")
                print(OK, f"{provider.title} отвечает")
            except Exception as error:
                print(FAIL, f"{provider.title}: {error}")
                problems += 1
    else:
        print(INFO, "ответы моделей не проверялись (запустите с --online, потратится по 1 запросу)")
    print("\nВсё готово! Запуск сайта: python -m streamlit run app.py" if not problems else "\nЕсть проблемы.")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())

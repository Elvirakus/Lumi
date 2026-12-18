from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

import web

APP = str(Path(__file__).resolve().parent.parent / "app.py")


@pytest.fixture
def site(tmp_path, monkeypatch):
    monkeypatch.setenv("LUMI_DEMO", "1")
    monkeypatch.setenv("LUMI_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ADMIN_EMAILS", "admin@test.kz")
    monkeypatch.setenv("PASSWORD_ITERATIONS", "1000")
    web.system.clear()
    app = AppTest.from_file(APP, default_timeout=30)
    app.run()
    for provider in web.system().providers:
        provider.unwrap()._delay = 0
    yield app
    web.system.clear()


def register(app, email="user@test.kz", name="Тест Пользователь"):
    app.text_input[2].input(name)
    app.text_input[3].input(email)
    app.text_input[4].input("secret123")
    app.text_input[5].input("secret123")
    app.checkbox[0].check()
    app.button[1].click()
    return app.run()


def ask(app, text):
    app.chat_input[0].set_value(text)
    return app.run()


def test_login_screen_is_shown_first(site):
    assert not site.exception
    assert [tab.label for tab in site.tabs] == ["Вход", "Регистрация"]
    assert not site.chat_input


def test_registration_errors_are_shown(site):
    site.text_input[2].input("Тест")
    site.text_input[3].input("bad-email")
    site.button[1].click()
    site.run()
    assert "корректную электронную почту" in site.error[0].value


def test_register_and_ask_question(site):
    register(site)
    assert site.chat_input
    ask(site, "Привет! Как дела?")
    assert not site.exception
    messages = site.chat_message
    assert len(messages) == 2
    assert "Демо-ответ модели Groq" in messages[1].markdown[0].value


def test_repeated_question_comes_from_cache(site):
    register(site)
    ask(site, "Привет! Как дела?")
    ask(site, "Привет! Как дела?")
    chips = [m.value for m in site.chat_message[3].markdown if "lm-chips" in m.value]
    assert "из кэша" in chips[0]


def test_complex_question_goes_to_powerful_model(site):
    register(site)
    ask(site, "Напиши код на Python для сортировки списка и объясни алгоритм")
    assert "Groq Pro" in site.chat_message[1].markdown[0].value


def test_wrong_password_is_rejected(site):
    register(site)
    app = AppTest.from_file(APP, default_timeout=30)
    app.run()
    app.text_input[0].input("user@test.kz")
    app.text_input[1].input("wrong123")
    app.button[0].click()
    app.run()
    assert "Неверная почта или пароль" in app.error[0].value


def test_personal_limit_is_enforced(site):
    web.system().admin.set_user_daily_limit(1)
    register(site)
    ask(site, "первый вопрос")
    ask(site, "второй вопрос")
    assert "Лимит на сегодня исчерпан" in site.warning[0].value


def test_only_admin_gets_admin_page(site):
    register(site, email="admin@test.kz", name="Админ Тест")
    assert "admin" in site.session_state["pages"]
    assert "администратор" in " ".join(m.value for m in site.sidebar.markdown).lower()


def test_regular_user_has_no_admin_page(site):
    register(site)
    assert "admin" not in site.session_state["pages"]


def render_all_pages():
    import web

    for page in (web.models_page, web.stats_page, web.admin_page):
        page()


def test_info_and_admin_pages_render_with_data(site):
    register(site, email="admin@test.kz", name="Админ Тест")
    ask(site, "Привет! Как дела?")
    ask(site, "Привет! Как дела?")
    pages = AppTest.from_function(render_all_pages, default_timeout=30)
    pages.run()
    assert not pages.exception
    assert any(metric.value == "2" for metric in pages.metric)
    assert any("Groq Pro" in text.value for text in pages.markdown)


def test_login_survives_page_refresh(site):
    register(site)
    token = site.session_state["token"]
    again = AppTest.from_file(APP, default_timeout=30)
    again.query_params["s"] = token
    again.run()
    assert again.chat_input
    assert not again.tabs


def test_logout_forgets_session(site):
    register(site)
    token = site.session_state["token"]
    next(b for b in site.sidebar.button if b.label == "Выйти").click()
    site.run()
    again = AppTest.from_file(APP, default_timeout=30)
    again.query_params["s"] = token
    again.run()
    assert not again.chat_input


def test_greeting_depends_on_time_of_day():
    from datetime import datetime

    assert web.greeting_text("Аида Кусаинова", datetime(2026, 1, 1, 8)) == "Доброе утро, Аида"
    assert web.greeting_text("Аида", datetime(2026, 1, 1, 14)).startswith("Добрый день")
    assert web.greeting_text("Аида", datetime(2026, 1, 1, 20)).startswith("Добрый вечер")
    assert "сова" in web.greeting_text("Аида", datetime(2026, 1, 1, 2))
    assert web.initials("Аида Кусаинова") == "АК"


def test_meter_colors_follow_usage():
    assert "ok" in web.meter(1, 1000) and "width:3.0%" in web.meter(1, 1000)
    assert "warn" in web.meter(60, 100)
    assert "high" in web.meter(95, 100)
    assert "width:0.0%" in web.meter(0, 100)


def test_trace_only_for_admin_and_greeting_after_first_chat(site):
    register(site)
    ask(site, "Привет! Как дела?")
    assert not [e for e in site.chat_message[1].expander if "Путь" in e.label]
    site.session_state["chat_id"] = None
    site.run()
    assert any("lm-greeting" in m.value for m in site.markdown)


def test_admin_sees_request_trace(site):
    register(site, email="admin@test.kz", name="Админ Тест")
    ask(site, "Привет! Как дела?")
    assert [e for e in site.chat_message[1].expander if "Путь" in e.label]

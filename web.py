"""Веб-интерфейс Lumi на Streamlit: вход, чат, модели, статистика и админ-панель."""
import base64
import html
import time
from datetime import datetime, timedelta, timezone
from functools import cache
from pathlib import Path

import pandas as pd
import streamlit as st

from accounts import AuthError
from core import AccessDenied, ProviderError
from gateway import STRATEGIES, AllModelsFailed, LumiSystem

ASSETS = Path(__file__).resolve().parent / "assets"
TIERS = {"light": "лёгкая", "heavy": "мощная"}
CONSENT = "Согласен(на) на обработку имени и почты"
EXAMPLES = [
    "Объясни простыми словами, что такое API",
    "Придумай название для уютной кофейни",
    "Переведи на казахский: спасибо за помощь",
]
LOCAL_TIME = timezone(timedelta(hours=5))
ACCENTS = {"Groq": "blue", "Google": "pink", "Cohere": "lime", "OpenRouter": "violet"}


@st.cache_resource(show_spinner="Запускаем Lumi…")
def system() -> LumiSystem:
    return LumiSystem()


@cache
def icon_data() -> str:
    return base64.b64encode((ASSETS / "logo_small.png").read_bytes()).decode()


def mascot(name: str, width: int) -> None:
    path = ASSETS / f"mascot_{name}.png"
    if path.exists():
        st.image(str(path), width=width)


def brand() -> None:
    st.markdown(f'<div class="lm-brand"><img src="data:image/png;base64,{icon_data()}" alt="">Lumi</div>',
                unsafe_allow_html=True)


def title(text: str) -> None:
    st.markdown(f'<div class="lm-title">{html.escape(text)}</div>', unsafe_allow_html=True)


def muted(text: str) -> None:
    st.markdown(f'<div class="lm-muted">{html.escape(text)}</div>', unsafe_allow_html=True)


def chips(meta: dict) -> None:
    items = [(meta.get("title", ""), "model"), (f'{meta.get("level", "")} вопрос', "")]
    items.append(("⚡ из кэша", "cache") if meta.get("cached") else (f'{meta.get("seconds", 0):.1f} с', ""))
    if meta.get("fallback"):
        items.append(("ответила запасная модель", "fallback"))
    if meta.get("hidden"):
        items.append((f'🔒 скрыто данных: {meta["hidden"]}', "private"))
    inner = "".join(f'<span class="lm-chip {kind}">{html.escape(text)}</span>' for text, kind in items)
    st.markdown(f'<div class="lm-chips">{inner}</div>', unsafe_allow_html=True)


def trace(steps: list[dict]) -> None:
    rows = []
    for step in steps:
        pattern = html.escape(step["pattern"])
        css = "lm-step" if step.get("ok", True) else "lm-step fail"
        rows.append(f'<div class="{css}"><span class="lm-tag {pattern}">{pattern}</span>'
                    f'<span>{html.escape(step["text"])}</span></div>')
    st.markdown("".join(rows), unsafe_allow_html=True)


def meter(used: int, limit: int) -> str:
    share = min(used / limit, 1.0) if limit else 1.0
    level = "ok" if share < 0.5 else "warn" if share < 0.8 else "high"
    width = max(share * 100, 3.0) if used else 0.0
    return f'<div class="lm-meter"><div class="lm-meter-fill {level}" style="width:{width:.1f}%"></div></div>'


def greeting_text(name: str, now: datetime | None = None) -> str:
    hour = (now or datetime.now(LOCAL_TIME)).hour
    first = name.split()[0] if name.split() else ""
    if 5 <= hour < 12:
        return f"Доброе утро, {first}"
    if 12 <= hour < 17:
        return f"Добрый день, {first}"
    if 17 <= hour < 23:
        return f"Добрый вечер, {first}"
    return f"Привет, сова {first} 🦉".replace("  ", " ")


def initials(name: str) -> str:
    return "".join(word[0] for word in name.split()[:2]).upper() or "L"


def email() -> str | None:
    return st.session_state.get("email")


def sign_in(address: str, provider: str = "password", remember: bool = True) -> None:
    st.session_state.email = address
    st.session_state.provider = provider
    st.session_state.last_seen = time.time()
    if remember:
        st.session_state.token = system().sessions.create(address)


def keep_token_in_address() -> None:
    token = st.session_state.get("token")
    if token and st.query_params.get("s") != token:
        st.query_params["s"] = token


def restore_session(app: LumiSystem) -> None:
    if email():
        return
    address = app.sessions.resolve(st.query_params.get("s", ""))
    if address and app.users.get(address):
        sign_in(address, remember=False)
        st.session_state.token = st.query_params["s"]


def sign_out() -> None:
    provider = st.session_state.get("provider")
    system().sessions.revoke(st.session_state.get("token") or st.query_params.get("s", ""))
    st.query_params.clear()
    for key in list(st.session_state.keys()):
        del st.session_state[key]
    if provider == "google":
        st.logout()


def expired(timeout_minutes: int) -> bool:
    last_seen, now = st.session_state.get("last_seen"), time.time()
    st.session_state.last_seen = now
    return last_seen is not None and now - last_seen > timeout_minutes * 60


def google_enabled() -> bool:
    try:
        return "auth" in st.secrets
    except Exception:
        return False


def accept_google_user(app: LumiSystem) -> None:
    if email() or not google_enabled() or not st.user.is_logged_in:
        return
    address = st.user.get("email")
    if address:
        user = app.users.ensure_external(address, st.user.get("name", ""), "google")
        sign_in(user["email"], provider="google")


def user_gateway(app: LumiSystem):
    choice = (
        st.session_state.get("strategy", "complexity"),
        st.session_state.get("fixed_model", ""),
        st.session_state.get("fallback", True),
    )
    if st.session_state.get("gateway_choice") != choice:
        strategy = app.strategy(*choice)
        if "gateway" in st.session_state:
            st.session_state.gateway.set_strategy(strategy)
        else:
            st.session_state.gateway = app.gateway(strategy)
        st.session_state.gateway_choice = choice
    return app.access(st.session_state.gateway, email())


def auth_page(app: LumiSystem) -> None:
    st.navigation([st.Page(lambda: None, title="Вход", url_path="login")], position="hidden")
    st.markdown("<style>[data-testid='stSidebar'],[data-testid='stSidebarCollapsedControl']"
                "{display:none !important;}</style>", unsafe_allow_html=True)
    left, _, right = st.columns([1.1, 0.12, 1], vertical_alignment="center")
    with left:
        brand()
        st.markdown('<div class="lm-hero">Один интерфейс.<br><span>Много моделей.</span></div>',
                    unsafe_allow_html=True)
        muted("Задайте вопрос — Lumi выберет нейросеть, которая ответит лучше всего.")
        st.markdown(
            '<div class="lm-features">'
            '<div class="lm-feature violet"><b>6 нейросетей — одно окно</b>'
            '<span>Groq, Gemini, Cohere и OpenRouter — без лишних вкладок</span></div>'
            '<div class="lm-feature lime"><b>Умный выбор</b>'
            '<span>простой вопрос — быстрой модели, сложный — мощной</span></div>'
            '<div class="lm-feature pink"><b>Всегда на связи</b>'
            '<span>если одна нейросеть молчит, ответит другая</span></div>'
            '<div class="lm-feature blue"><b>Личное — под замком</b>'
            '<span>ИИН, карты и телефоны скрываются до отправки</span></div>'
            '</div>', unsafe_allow_html=True)
    with right:
        picture, _ = st.columns([1, 1.6])
        with picture:
            mascot("wave", 150)
        with st.container(border=True, key="auth_card"):
            login_tab, register_tab = st.tabs(["Вход", "Регистрация"])
            with login_tab:
                login_form(app)
            with register_tab:
                register_form(app)
            if google_enabled():
                st.button("Войти через Google", on_click=st.login, width="stretch")
        if app.settings.demo:
            st.caption("Демо-режим: ответы нейросетей имитируются.")


def login_form(app: LumiSystem) -> None:
    with st.form("login", border=False):
        address = st.text_input("Электронная почта", placeholder="name@example.com")
        password = st.text_input("Пароль", type="password")
        submitted = st.form_submit_button("Войти", type="primary", width="stretch")
    if submitted:
        try:
            user = app.users.login(address, password)
        except AuthError as error:
            st.error(str(error))
        else:
            sign_in(user["email"])
            st.rerun()


def register_form(app: LumiSystem) -> None:
    with st.form("register", border=False):
        name = st.text_input("Имя и фамилия")
        address = st.text_input("Электронная почта", placeholder="name@example.com", key="register_email")
        password = st.text_input("Пароль", type="password", help="Не короче 8 символов, буквы и цифры")
        repeat = st.text_input("Повторите пароль", type="password")
        consent = st.checkbox(CONSENT)
        submitted = st.form_submit_button("Создать аккаунт", type="primary", width="stretch")
    if submitted:
        try:
            user = app.users.register(name, address, password, repeat, consent)
        except AuthError as error:
            st.error(str(error))
        else:
            sign_in(user["email"])
            st.rerun()


def sidebar(app: LumiSystem, user: dict, admin: bool) -> None:
    with st.sidebar:
        if st.button("Новый чат", icon=":material/add:", type="primary", width="stretch"):
            st.session_state.chat_id = None
            st.switch_page(st.session_state.pages["chat"])
        model_settings(app)
        chat_list(app, user["email"])
        account(app, user, admin)


def model_settings(app: LumiSystem) -> None:
    st.markdown('<div class="lm-side-title">Выбор модели</div>', unsafe_allow_html=True)
    st.selectbox("Как выбирать модель", list(STRATEGIES), format_func=STRATEGIES.get, key="strategy",
                 label_visibility="collapsed")
    if st.session_state.get("strategy") == "fixed":
        names = {p.name: p.title for p in app.providers}
        st.selectbox("Модель", list(names), format_func=names.get, key="fixed_model", label_visibility="collapsed")
    st.toggle("Запасные модели", value=True, key="fallback",
              help="Если выбранная модель не ответит, вопрос получит следующая")


def chat_list(app: LumiSystem, address: str) -> None:
    chats = [chat for chat in app.chats.list(address) if chat["messages"]]
    if not chats:
        return
    query = ""
    if len(chats) > 5:
        query = st.text_input("Поиск по чатам", key="chat_search", placeholder="Поиск по чатам",
                              icon=":material/search:", label_visibility="collapsed")
        if query:
            found = {chat["id"] for chat in app.chats.search(address, query)}
            chats = [chat for chat in chats if chat["id"] in found]
    pinned = [chat for chat in chats if chat.get("pinned")]
    recent = [chat for chat in chats if not chat.get("pinned")][:20]
    for title, group in (("Закреплённые", pinned), ("Недавние", recent)):
        if group:
            st.markdown(f'<div class="lm-side-title">{title}</div>', unsafe_allow_html=True)
            for chat in group:
                chat_row(app, address, chat)
    if query and not chats:
        muted("Ничего не найдено")


def chat_row(app: LumiSystem, address: str, chat: dict) -> None:
    current = chat["id"] == st.session_state.get("chat_id")
    left, right = st.columns([6, 1], gap="small", vertical_alignment="center")
    if left.button(chat["title"], key=f"open_{chat['id']}", width="stretch",
                   type="secondary" if current else "tertiary"):
        st.session_state.chat_id = chat["id"]
        st.switch_page(st.session_state.pages["chat"])
    with right.popover("⋯", type="tertiary", key=f"menu_{chat['id']}"):
        pinned = chat.get("pinned", False)
        if st.button("Открепить" if pinned else "Закрепить", icon=":material/push_pin:", key=f"pin_{chat['id']}"):
            app.chats.pin(address, chat["id"], not pinned)
            st.rerun()
        if st.button("Удалить", icon=":material/delete:", key=f"delete_{chat['id']}"):
            app.chats.delete(address, chat["id"])
            if current:
                st.session_state.chat_id = None
            st.rerun()


def account(app: LumiSystem, user: dict, admin: bool) -> None:
    plan = "Администратор" if admin else "Бесплатный план"
    st.markdown('<div class="lm-side-gap"></div>', unsafe_allow_html=True)
    left, right = st.columns([5, 1], gap="small", vertical_alignment="center")
    left.markdown(
        f'<div class="lm-account"><div class="lm-avatar">{html.escape(initials(user["name"]))}</div>'
        f'<div class="lm-account-text"><b>{html.escape(user["name"])}</b><span>{html.escape(plan)}</span></div></div>',
        unsafe_allow_html=True)
    with right.popover("", icon=":material/settings:", type="tertiary"):
        st.markdown(f'<div class="lm-muted">{html.escape(user["email"])}</div>', unsafe_allow_html=True)
        if not admin:
            used, limit = app.users.usage(user["email"])
            st.markdown(f'<div class="lm-meter-label">Вопросов сегодня: <b>{used}</b> из {limit}</div>'
                        f'{meter(used, limit)}', unsafe_allow_html=True)
        if st.button("Выйти", icon=":material/logout:", width="stretch"):
            sign_out()
            st.rerun()


def chat_page() -> None:
    app = system()
    address = email()
    chat_id = st.session_state.get("chat_id")
    chat = app.chats.get(address, chat_id) if chat_id else None
    messages = chat["messages"] if chat else []
    if not messages:
        if any(item["messages"] for item in app.chats.list(address)):
            greeting(app.users.get(address)["name"])
        else:
            first_welcome()
    for message in messages:
        show_message(message)
    prompt = st.chat_input("Спросите что-нибудь…", max_chars=app.settings.max_prompt_chars)
    prompt = prompt or st.session_state.pop("example", None)
    if prompt:
        ask(app, address, chat, prompt)


def greeting(name: str) -> None:
    st.markdown(f'<div class="lm-greeting"><div class="lm-hello">{html.escape(greeting_text(name))}</div>'
                '<div class="lm-muted">О чём поговорим сегодня?</div></div>', unsafe_allow_html=True)


def first_welcome() -> None:
    left, right = st.columns([1, 3], vertical_alignment="center")
    with left:
        mascot("wave", 160)
    right.markdown('<div class="lm-hello">Привет! Я Lumi</div>', unsafe_allow_html=True)
    with right:
        muted("Задайте любой вопрос — я сама подберу для него подходящую нейросеть.")
    columns = st.columns(len(EXAMPLES))
    for index, example in enumerate(EXAMPLES):
        if columns[index].button(example, key=f"example_{index}", width="stretch"):
            st.session_state.example = example
            st.rerun()


def show_message(message: dict) -> None:
    meta = message.get("meta", {})
    avatar = ":material/person:" if message["role"] == "user" else str(ASSETS / "avatar.png")
    with st.chat_message(message["role"], avatar=avatar):
        st.markdown(message["content"])
        if message["role"] == "assistant":
            chips(meta)
            if st.session_state.get("is_admin") and meta.get("trace"):
                with st.expander("Путь запроса (видно только администратору)"):
                    trace(meta["trace"])


def ask(app: LumiSystem, address: str, chat: dict | None, prompt: str) -> None:
    if chat is None:
        chat = app.chats.create(address)
        st.session_state.chat_id = chat["id"]
    show_message({"role": "user", "content": prompt})
    waiting = st.empty()
    with waiting.container():
        left, right = st.columns([1, 5], vertical_alignment="center")
        with left:
            mascot("happy", 90)
        right.markdown("**Lumi выбирает модель и ждёт ответ…**")
    try:
        result = user_gateway(app).ask(prompt)
    except AccessDenied as error:
        waiting.empty()
        st.warning(str(error))
        return
    except AllModelsFailed as error:
        waiting.empty()
        mascot("switch", 110)
        st.error("Ни одна модель не ответила. Попробуйте позже или выберите другую стратегию.")
        with st.expander("Подробности"):
            for line in error.errors:
                st.write("•", line)
        return
    except ProviderError as error:
        waiting.empty()
        st.error(str(error))
        return
    meta = {
        "provider": result.provider, "title": result.title, "level": result.level,
        "seconds": round(result.seconds, 2), "cached": result.cached, "fallback": result.fallback,
        "hidden": result.hidden,
        "trace": [{"pattern": s.pattern, "text": s.text, "ok": s.ok} for s in result.trace],
    }
    app.chats.add_message(address, chat["id"], "user", prompt)
    app.chats.add_message(address, chat["id"], "assistant", result.text, meta)
    st.rerun()


def models_page() -> None:
    app = system()
    head, picture = st.columns([4, 1], vertical_alignment="center")
    with head:
        title("Модели")
        muted("Нейросети, которые работают внутри Lumi. Выбирать вручную не нужно — Lumi сделает это сам.")
    with picture:
        mascot("switch", 110)
    disabled = app.admin.disabled_models()
    columns = st.columns(2)
    for index, provider in enumerate(app.providers):
        columns[index % 2].markdown(model_card(app, provider.profile, provider.profile.name in disabled),
                                    unsafe_allow_html=True)
    if app.missing:
        st.markdown("#### Не подключены")
        for profile, reason in app.missing:
            st.write(f"• **{profile.title}** — {reason}")


def model_card(app: LumiSystem, profile, off: bool) -> str:
    avg = app.stats.avg_time(profile.name)
    status = '<span class="lm-status off">● отключена</span>' if off else '<span class="lm-status on">● работает</span>'
    speed = f"⏱ отвечает в среднем за {avg:.1f} с" if avg else "⏱ скорость появится после первых ответов"
    return (
        f'<div class="lm-model {ACCENTS.get(profile.company, "blue")}">'
        f'<div class="lm-model-head"><span class="lm-model-name">{html.escape(profile.title)}</span>'
        f'<span class="lm-badge {profile.tier}">{TIERS[profile.tier]}</span>{status}</div>'
        f'<div class="lm-model-sub">{html.escape(profile.company)} · <code>{html.escape(profile.model)}</code></div>'
        f'<div class="lm-model-text">{html.escape(profile.strengths.capitalize())}</div>'
        f'<div class="lm-model-foot"><span>{speed}</span></div></div>'
    )


def stats_page() -> None:
    app = system()
    title("Статистика и экономия")
    summary, data = app.stats.summary(), app.stats.snapshot()
    a, b, c, d = st.columns(4)
    a.metric("Всего ответов", summary["answers"])
    b.metric("Из кэша", f"{summary['cache_share']:.0%}", help="Ответы без обращения к модели")
    c.metric("Лёгкая модель", f"{summary['light_share']:.0%}", help="Доля настоящих вызовов лёгких моделей")
    d.metric("Переходов на запасную", summary["fallbacks"])
    if not data["models"]:
        mascot("wave", 150)
        st.info("Статистика появится после первых вопросов.")
        return
    titles = {p.name: p.title for p in app.providers}
    rows = [{
        "Модель": titles.get(name, name), "Ответов": item["answers"], "Из кэша": item["cache_hits"],
        "Ошибок": item["errors"], "Отказов по лимиту": item["limit_refusals"],
        "Ср. время, с": round(item["total_time"] / item["timed"], 2) if item["timed"] else None,
    } for name, item in data["models"].items()]
    table = pd.DataFrame(rows).sort_values("Ответов", ascending=False)
    left, right = st.columns(2)
    left.markdown("**Ответы по моделям**")
    left.bar_chart(table.set_index("Модель")["Ответов"], horizontal=True, color="#3D5AFE")
    right.markdown("**Вопросы по сложности**")
    right.bar_chart(pd.Series(data["levels"], name="Вопросов"), horizontal=True, color="#FF4FD8")
    st.markdown("**Подробно по моделям**")
    st.dataframe(table, hide_index=True, width="stretch")


def admin_page() -> None:
    app = system()
    title("Панель администратора")
    users_tab, models_tab, log_tab, service_tab = st.tabs(["Пользователи", "Модели и лимиты", "Журнал", "Обслуживание"])
    with users_tab:
        admin_users(app)
    with models_tab:
        admin_models(app)
    with log_tab:
        admin_log(app)
    with service_tab:
        admin_service(app)


def admin_users(app: LumiSystem) -> None:
    users = app.users.all()
    rows = []
    for address, user in users.items():
        used, _ = app.users.usage(address)
        rows.append({
            "Имя": user["name"], "Почта": address,
            "Роль": "администратор" if app.users.is_admin(address) else "пользователь",
            "Вход": "Google" if user.get("provider") == "google" else "почта и пароль",
            "Создан": user["created_at"], "Вопросов сегодня": used,
            "Заблокирован": "да" if app.users.is_locked(user) else "нет",
        })
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
    if not users:
        return
    chosen = st.selectbox("Пользователь", list(users), format_func=lambda a: f"{users[a]['name']} — {a}")
    a, b, c = st.columns(3)
    if a.button("Разблокировать", width="stretch"):
        app.users.unlock(chosen)
        st.toast("Пользователь разблокирован")
    if b.button("Сбросить счётчик вопросов", width="stretch"):
        app.users.reset_usage(chosen)
        st.toast("Счётчик сброшен")
    if c.button("Удалить аккаунт", width="stretch", disabled=app.users.is_admin(chosen)):
        app.users.delete(chosen)
        app.store.delete(app.chats.collection, chosen)
        st.rerun()


def admin_models(app: LumiSystem) -> None:
    names = {p.name: p.title for p in app.providers}
    current = app.admin.disabled_models() & set(names)
    enabled = st.multiselect("Включённые модели", list(names), default=[n for n in names if n not in current],
                             format_func=names.get)
    limit = st.number_input("Личный лимит вопросов в день", min_value=1, max_value=1000, value=app.users.daily_limit())
    hide = st.toggle("Скрывать персональные данные перед отправкой модели (ИИН, карты, телефоны, почта)",
                     value=app.admin.hide_personal_data())
    if st.button("Сохранить", type="primary"):
        if not enabled:
            st.error("Оставьте включённой хотя бы одну модель")
        else:
            app.admin.set_disabled_models(set(names) - set(enabled))
            app.admin.set_user_daily_limit(limit)
            app.admin.set_hide_personal_data(hide)
            st.toast("Настройки сохранены")
    st.divider()
    st.markdown("**Общий запас запросов на сегодня** — один на всех пользователей, чтобы не выйти "
                "за бесплатный тариф каждой нейросети")
    for provider in app.providers:
        used, limit = app.usage.used(provider.name), provider.profile.daily_limit
        st.markdown(f'<div class="lm-meter-label">{html.escape(provider.title)}: <b>{used}</b> из {limit}</div>'
                    f'{meter(used, limit)}', unsafe_allow_html=True)


def admin_log(app: LumiSystem) -> None:
    entries = app.audit.entries()
    if not entries:
        st.info("Журнал пуст.")
        return
    table = pd.DataFrame(entries)[["at", "type", "model", "user", "seconds", "detail"]]
    table.columns = ["Время", "Событие", "Модель", "Пользователь", "Секунд", "Подробности"]
    table["Секунд"] = table["Секунд"].round(2)
    st.dataframe(table, hide_index=True, width="stretch")


def admin_service(app: LumiSystem) -> None:
    st.caption(f"Хранилище: {app.store.kind}")
    a, b, c = st.columns(3)
    if a.button("Очистить кэш", width="stretch"):
        app.clear_cache()
        st.toast("Кэш очищен")
    if b.button("Сбросить статистику", width="stretch"):
        app.stats.reset()
        st.toast("Статистика сброшена")
    if c.button("Очистить журнал", width="stretch"):
        app.audit.clear()
        st.toast("Журнал очищен")


def run() -> None:
    st.set_page_config(page_title="Lumi", page_icon=str(ASSETS / "logo_small.png"), layout="wide")
    st.markdown(f"<style>{(ASSETS / 'style.css').read_text(encoding='utf-8')}</style>", unsafe_allow_html=True)
    try:
        app = system()
    except Exception as error:
        st.error(f"Не удалось запустить Lumi: {type(error).__name__}. Проверьте настройки и базу данных.")
        st.stop()
    if not app.providers:
        st.error("Ни одна модель не подключена: добавьте API-ключи в .env (см. README) или включите LUMI_DEMO=1.")
        st.stop()
    accept_google_user(app)
    restore_session(app)
    if email() and expired(app.settings.session_timeout_minutes):
        sign_out()
        mascot("wave", 120)
        st.warning("Сессия завершена из-за бездействия. Войдите снова.")
    user = app.users.get(email()) if email() else None
    if user is None:
        auth_page(app)
        return
    admin = app.users.is_admin(user["email"])
    st.session_state.is_admin = admin
    pages = {
        "chat": st.Page(chat_page, title="Чат", icon=":material/chat:", url_path="chat", default=True),
        "models": st.Page(models_page, title="Модели", icon=":material/hub:", url_path="models"),
        "stats": st.Page(stats_page, title="Статистика", icon=":material/monitoring:", url_path="stats"),
    }
    if admin:
        pages["admin"] = st.Page(admin_page, title="Админ-панель", icon=":material/admin_panel_settings:",
                                 url_path="admin")
    st.session_state.pages = pages
    keep_token_in_address()
    st.logo(str(ASSETS / "logo.png"), size="large", icon_image=str(ASSETS / "logo_small.png"))
    navigation = st.navigation(list(pages.values()))
    sidebar(app, user, admin)
    try:
        navigation.run()
    except ProviderError as error:
        st.error(str(error))

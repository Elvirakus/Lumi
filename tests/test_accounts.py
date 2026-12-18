import pytest

from accounts import AuthError, PasswordHasher, UserService


class Clock:
    now = 1_000_000.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def users(store, settings, clock):
    return UserService(store, settings, clock=clock)


def register(users, email="elvira@test.kz", password="secret123"):
    return users.register("Эльвира Кусаинова", email, password, password, True)


def test_password_is_stored_only_as_salted_hash(users, store):
    register(users)
    saved = store.get("users", "elvira@test.kz")["password"]
    assert "secret123" not in saved and saved.startswith("pbkdf2_sha256$")
    hasher = PasswordHasher(1000)
    assert hasher.hash("same1234") != hasher.hash("same1234")
    assert hasher.verify("same1234", hasher.hash("same1234"))
    assert not hasher.verify("other123", hasher.hash("same1234"))
    assert not hasher.verify("x", "broken")


@pytest.mark.parametrize("name,email,password,repeat,consent,message", [
    ("Э", "a@b.kz", "secret123", "secret123", True, "имя"),
    ("Эльвира", "not-an-email", "secret123", "secret123", True, "почту"),
    ("Эльвира", "a@b.kz", "short1", "short1", True, "8 символов"),
    ("Эльвира", "a@b.kz", "onlyletters", "onlyletters", True, "буквы и цифры"),
    ("Эльвира", "a@b.kz", "secret123", "secret124", True, "не совпадают"),
    ("Эльвира", "a@b.kz", "secret123", "secret123", False, "согласие"),
])
def test_registration_rules(users, name, email, password, repeat, consent, message):
    with pytest.raises(AuthError, match=message):
        users.register(name, email, password, repeat, consent)


def test_email_is_unique_and_case_insensitive(users):
    register(users)
    with pytest.raises(AuthError, match="уже существует"):
        register(users, email="  ELVIRA@test.kz ")
    assert users.login("Elvira@Test.kz", "secret123")["name"] == "Эльвира Кусаинова"


def test_wrong_password_and_unknown_email_give_same_message(users):
    register(users)
    for email, password in [("elvira@test.kz", "wrong123"), ("nobody@test.kz", "secret123")]:
        with pytest.raises(AuthError, match="Неверная почта или пароль"):
            users.login(email, password)


def test_account_is_locked_after_five_failures(users, clock):
    register(users)
    for _ in range(5):
        with pytest.raises(AuthError):
            users.login("elvira@test.kz", "wrong123")
    with pytest.raises(AuthError, match="Попробуйте через 15"):
        users.login("elvira@test.kz", "secret123")
    clock.now += 15 * 60 + 1
    assert users.login("elvira@test.kz", "secret123")


def test_admin_can_unlock(users):
    register(users)
    for _ in range(5):
        with pytest.raises(AuthError):
            users.login("elvira@test.kz", "wrong123")
    users.unlock("elvira@test.kz")
    assert users.login("elvira@test.kz", "secret123")


def test_admin_role_comes_only_from_settings(users):
    register(users, email="admin@test.kz")
    register(users, email="user@test.kz")
    assert users.is_admin("ADMIN@test.kz")
    assert not users.is_admin("user@test.kz")


def test_personal_usage_and_admin_limit(users, store):
    register(users)
    users.add_usage("elvira@test.kz")
    assert users.usage("elvira@test.kz") == (1, 50)
    store.put("settings", "admin", {"user_daily_limit": 10})
    assert users.usage("elvira@test.kz") == (1, 10)
    users.reset_usage("elvira@test.kz")
    assert users.usage("elvira@test.kz")[0] == 0


def test_google_user_has_no_password(users):
    user = users.ensure_external("Student@gmail.com", "Студент", "google")
    assert user["password"] == "" and user["provider"] == "google"
    with pytest.raises(AuthError):
        users.login("student@gmail.com", "")


def test_chats_belong_to_one_user(system, user):
    chat = system.chats.create(user)
    system.chats.add_message(user, chat["id"], "user", "Как работает кэш?")
    system.chats.add_message(user, chat["id"], "assistant", "Так", {"provider": "groq"})
    saved = system.chats.get(user, chat["id"])
    assert saved["title"] == "Как работает кэш?" and len(saved["messages"]) == 2
    assert system.chats.list("other@test.kz") == []
    system.chats.delete(user, chat["id"])
    assert system.chats.list(user) == []


def test_remembered_session_restores_and_expires(store, clock):
    from accounts import SessionService

    sessions = SessionService(store, days=1, clock=clock)
    token = sessions.create("elvira@test.kz")
    assert sessions.resolve(token) == "elvira@test.kz"
    assert token not in str(store.items("sessions"))
    assert sessions.resolve("fake-token") is None
    clock.now += 24 * 3600 + 1
    assert sessions.resolve(token) is None


def test_revoked_session_is_gone(store, clock):
    from accounts import SessionService

    sessions = SessionService(store, clock=clock)
    token = sessions.create("elvira@test.kz")
    sessions.revoke(token)
    assert sessions.resolve(token) is None


def test_chats_pin_search_and_recent_order(system, user):
    first = system.chats.create(user)
    second = system.chats.create(user)
    system.chats.add_message(user, first["id"], "user", "Переведи на казахский")
    assert system.chats.list(user)[0]["id"] == first["id"]
    system.chats.pin(user, second["id"])
    assert system.chats.get(user, second["id"])["pinned"]
    assert [c["id"] for c in system.chats.search(user, "казах")] == [first["id"]]
    assert len(system.chats.search(user, "  ")) == 2
    system.chats.pin(user, second["id"], False)
    assert not system.chats.get(user, second["id"])["pinned"]


def test_pinned_chat_survives_chat_limit(system, user):
    pinned = system.chats.create(user)
    system.chats.pin(user, pinned["id"])
    for _ in range(system.chats.max_chats):
        system.chats.create(user)
    assert system.chats.get(user, pinned["id"])
    assert len(system.chats.list(user)) == system.chats.max_chats

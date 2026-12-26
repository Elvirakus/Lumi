import pytest

from core import AccessDenied
from filters import EmptyFilter, LengthFilter, PersonalDataFilter, PromptRequest, build_chain, iin_ok, luhn_ok
from proxies import PERSONAL_DATA_NOTE

IIN = "950115400009"
CARD = "4111 1111 1111 1111"


def hide(text: str) -> PromptRequest:
    return PersonalDataFilter().handle(PromptRequest(text))


def test_checksums():
    assert iin_ok(IIN)
    assert not iin_ok("950115400008")
    assert not iin_ok("951315400009")
    assert luhn_ok("4111111111111111")
    assert not luhn_ok("4111111111111112")


@pytest.mark.parametrize("text, mask, label", [
    (f"мой ИИН {IIN}", "[ИИН скрыт]", "ИИН"),
    (f"карта {CARD}", "[номер карты скрыт]", "карта"),
    ("карта 4111-1111-1111-1111", "[номер карты скрыт]", "карта"),
    ("звони +7 701 123 45 67", "[телефон скрыт]", "телефон"),
    ("звони 8(701)123-45-67", "[телефон скрыт]", "телефон"),
    ("звони 87011234567", "[телефон скрыт]", "телефон"),
    ("пиши elvira.k@iitu.edu.kz", "[почта скрыта]", "почта"),
])
def test_personal_data_is_hidden(text, mask, label):
    result = hide(text)
    assert mask in result.text
    assert result.found[label] == 1


@pytest.mark.parametrize("text", [
    "Реши уравнение x^2 - 5x + 6 = 0",
    "В 2026 году 365 дней",
    "Номер заказа 123456789012",
    "Число 4111111111111112",
    "Кодовое слово @lumi",
])
def test_ordinary_numbers_are_kept(text):
    result = hide(text)
    assert result.text == text
    assert not result.found


def test_everything_at_once_is_counted():
    result = hide(f"ИИН {IIN}, карта {CARD}, тел +77011234567, почта a@b.kz, ещё ИИН {IIN}")
    assert dict(result.found) == {"ИИН": 2, "карта": 1, "телефон": 1, "почта": 1}
    assert IIN not in result.text and "4111" not in result.text


def test_chain_order_and_stop():
    with pytest.raises(AccessDenied, match="пустой"):
        build_chain(100).handle(PromptRequest("   "))
    with pytest.raises(AccessDenied, match="длинный"):
        build_chain(10).handle(PromptRequest(f"ИИН {IIN}"))


def test_chain_can_be_assembled_by_hand():
    first = EmptyFilter()
    first.then(LengthFilter(50)).then(PersonalDataFilter())
    assert first.handle(PromptRequest(f"ИИН {IIN}")).text == "ИИН [ИИН скрыт]"


def test_chain_without_personal_filter_keeps_text():
    assert build_chain(100, hide_personal_data=False).handle(PromptRequest(f"ИИН {IIN}")).text == f"ИИН {IIN}"


def test_model_never_sees_personal_data(system, user):
    gateway, sent = system.gateway(), []
    real_ask = gateway.ask
    gateway.ask = lambda prompt, user=None: sent.append(prompt) or real_ask(prompt, user=user)
    result = system.access(gateway, user).ask(f"Заявление: ИИН {IIN}, телефон +7 701 123 45 67")
        assert sent == ["Заявление: ИИН [ИИН скрыт], телефон [телефон скрыт]" + PERSONAL_DATA_NOTE]
    assert result.hidden == 2
    assert any(step.pattern == "Chain" and "ИИН ×1" in step.text for step in result.trace)


def test_admin_can_turn_filter_off(system, user):
    system.admin.set_hide_personal_data(False)
    result = system.access(system.gateway(), user).ask(f"ИИН {IIN}")
    assert result.hidden == 0
    assert any("выключен" in step.text for step in result.trace if step.pattern == "Chain")

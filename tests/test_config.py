from config import load_settings


def test_settings_from_environment(monkeypatch, tmp_path):
    monkeypatch.setenv("LUMI_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ADMIN_EMAILS", " Admin@Test.kz , second@test.kz ")
    monkeypatch.setenv("USER_DAILY_LIMIT", "20")
    monkeypatch.setenv("GROQ_API_KEY", " key ")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-custom")
    settings = load_settings()
    assert settings.admin_emails == ("admin@test.kz", "second@test.kz")
    assert settings.user_daily_limit == 20
    assert settings.api_key("GROQ_API_KEY") == "key"
    assert settings.override("GEMINI_MODEL", "x") == "gemini-custom"
    assert settings.data_dir == tmp_path


def test_bad_numbers_fall_back_to_defaults(monkeypatch):
    monkeypatch.setenv("USER_DAILY_LIMIT", "много")
    assert load_settings().user_daily_limit == 50


def test_demo_mode_uses_separate_folder(monkeypatch):
    monkeypatch.delenv("LUMI_DATA_DIR", raising=False)
    monkeypatch.setenv("LUMI_DEMO", "1")
    settings = load_settings()
    assert settings.demo and settings.data_dir.name == "data_demo"

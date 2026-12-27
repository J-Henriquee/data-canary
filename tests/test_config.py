"""Testes de carregamento e validação das configurações do Canary."""

import pytest
from pydantic import ValidationError

from canary.config import Settings

ENV_VARS = {
    "CANARY_DB_NAME": "canary_test",
    "CANARY_DB_USER": "canary_user",
    "CANARY_DB_PASSWORD": "canary_fake_password",
    "CANARY_DB_PORT": "5432",
    "TARGET_DB_NAME": "target_test",
    "TARGET_DB_USER": "target_admin",
    "TARGET_DB_PASSWORD": "target_fake_password",
    "TARGET_DB_PORT": "5433",
    "TARGET_DB_RO_USER": "target_ro",
    "TARGET_DB_RO_PASSWORD": "ro_p@ss:fake",
}


@pytest.fixture
def valid_env(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    """Configura variáveis simuladas isoladas do ambiente real e do .env."""
    for key in (*ENV_VARS, "CANARY_DB_HOST", "TARGET_DB_HOST", "CANARY_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    for key, value in ENV_VARS.items():
        monkeypatch.setenv(key, value)
    return ENV_VARS


def test_loads_settings_from_env(valid_env: dict[str, str]) -> None:
    settings = Settings(_env_file=None)

    assert settings.canary_db_name == "canary_test"
    assert settings.canary_db_user == "canary_user"
    assert settings.canary_db_host == "localhost"
    assert settings.canary_db_port == 5432

    assert settings.target_db_name == "target_test"
    assert settings.target_db_user == "target_admin"
    assert settings.target_db_host == "localhost"
    assert settings.target_db_port == 5433
    assert settings.target_db_ro_user == "target_ro"


def test_builds_connection_urls(valid_env: dict[str, str]) -> None:
    settings = Settings(_env_file=None)

    assert (
        settings.canary_db_url.get_secret_value()
        == "postgresql+psycopg://canary_user:canary_fake_password@localhost:5432/canary_test"
    )
    assert (
        settings.target_db_url.get_secret_value()
        == "postgresql+psycopg://target_admin:target_fake_password@localhost:5433/target_test"
    )
    assert (
        settings.target_db_ro_url.get_secret_value()
        == "postgresql+psycopg://target_ro:ro_p%40ss%3Afake@localhost:5433/target_test"
    )


def test_passwords_do_not_leak_in_repr_or_str(valid_env: dict[str, str]) -> None:
    settings = Settings(_env_file=None)

    outputs = [
        repr(settings),
        str(settings),
        repr(settings.canary_db_url),
        str(settings.canary_db_url),
        repr(settings.target_db_url),
        str(settings.target_db_url),
        repr(settings.target_db_ro_url),
        str(settings.target_db_ro_url),
    ]
    secrets = (
        valid_env["CANARY_DB_PASSWORD"],
        valid_env["TARGET_DB_PASSWORD"],
        valid_env["TARGET_DB_RO_PASSWORD"],
        "ro_p%40ss%3Afake",
    )

    for output in outputs:
        for secret in secrets:
            assert secret not in output


def test_missing_required_variable_raises_validation_error(
    valid_env: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("TARGET_DB_RO_PASSWORD")

    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_empty_password_raises_validation_error(
    valid_env: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CANARY_DB_PASSWORD", "")

    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_custom_hosts_override_defaults(
    valid_env: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CANARY_DB_HOST", "canary-db")
    monkeypatch.setenv("TARGET_DB_HOST", "target-db")

    settings = Settings(_env_file=None)

    assert "@canary-db:5432/" in settings.canary_db_url.get_secret_value()
    assert "@target-db:5433/" in settings.target_db_url.get_secret_value()
    assert "@target-db:5433/" in settings.target_db_ro_url.get_secret_value()


def test_optional_canary_api_key_handling(
    valid_env: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    assert Settings(_env_file=None).canary_api_key is None

    monkeypatch.setenv("CANARY_API_KEY", "   ")
    assert Settings(_env_file=None).canary_api_key is None

    monkeypatch.setenv("CANARY_API_KEY", "super-secret-api-key")
    settings = Settings(_env_file=None)
    assert settings.canary_api_key is not None
    assert settings.canary_api_key.get_secret_value() == "super-secret-api-key"
    assert "super-secret-api-key" not in repr(settings)
    assert "super-secret-api-key" not in str(settings)

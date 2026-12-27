"""Configurações do Canary carregadas a partir de variáveis de ambiente."""

from urllib.parse import quote

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def _build_postgres_url(
    user: str,
    password: SecretStr,
    host: str,
    port: int,
    database: str,
) -> SecretStr:
    """Monta uma URL PostgreSQL com credenciais escapadas e protegidas por SecretStr."""
    encoded_user = quote(user, safe="")
    encoded_password = quote(password.get_secret_value(), safe="")
    encoded_db = quote(database, safe="")
    return SecretStr(
        f"postgresql+psycopg://{encoded_user}:{encoded_password}@{host}:{port}/{encoded_db}"
    )


class Settings(BaseSettings):
    """Configurações de conexão com os bancos canary-db e target-db."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Banco interno do Canary
    canary_db_name: str = Field(min_length=1)
    canary_db_user: str = Field(min_length=1)
    canary_db_password: SecretStr
    canary_db_host: str = Field(default="localhost", min_length=1)
    canary_db_port: int = Field(ge=1, le=65535)

    # Banco alvo monitorado
    target_db_name: str = Field(min_length=1)
    target_db_user: str = Field(min_length=1)
    target_db_password: SecretStr
    target_db_host: str = Field(default="localhost", min_length=1)
    target_db_port: int = Field(ge=1, le=65535)

    # Usuário somente leitura do banco alvo
    target_db_ro_user: str = Field(min_length=1)
    target_db_ro_password: SecretStr

    # Chave de API opcional (exigida nos endpoints protegidos da FastAPI)
    canary_api_key: SecretStr | None = None

    @field_validator("canary_api_key", mode="before")
    @classmethod
    def _empty_api_key_as_none(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator(
        "canary_db_password",
        "target_db_password",
        "target_db_ro_password",
    )
    @classmethod
    def _password_must_not_be_empty(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value():
            raise ValueError("a senha não pode ser vazia")
        return value

    @property
    def canary_db_url(self) -> SecretStr:
        return _build_postgres_url(
            user=self.canary_db_user,
            password=self.canary_db_password,
            host=self.canary_db_host,
            port=self.canary_db_port,
            database=self.canary_db_name,
        )

    @property
    def target_db_url(self) -> SecretStr:
        return _build_postgres_url(
            user=self.target_db_user,
            password=self.target_db_password,
            host=self.target_db_host,
            port=self.target_db_port,
            database=self.target_db_name,
        )

    @property
    def target_db_ro_url(self) -> SecretStr:
        return _build_postgres_url(
            user=self.target_db_ro_user,
            password=self.target_db_ro_password,
            host=self.target_db_host,
            port=self.target_db_port,
            database=self.target_db_name,
        )

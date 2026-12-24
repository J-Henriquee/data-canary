"""Carregador seguro de arquivos YAML de configuração de checks."""

from pathlib import Path

import yaml

from canary.checks.schemas import ChecksConfig


def load_checks_config(path: str | Path) -> ChecksConfig:
    """Lê e valida um arquivo YAML de checks usando yaml.safe_load."""
    file_path = Path(path)
    if not file_path.exists():
        raise FileNotFoundError(f"arquivo de checks não encontrado: {file_path}")
    if not file_path.is_file():
        raise ValueError(f"caminho de checks não é um arquivo: {file_path}")

    try:
        raw_content = file_path.read_text(encoding="utf-8")
        data = yaml.safe_load(raw_content)
    except yaml.YAMLError as exc:
        raise ValueError(f"YAML inválido em {file_path}: {exc}") from exc

    if not isinstance(data, dict):
        raise ValueError(
            f"a raiz do arquivo {file_path} deve ser um dicionário YAML"
        )

    return ChecksConfig.model_validate(data)

# Changelog

Todas as mudanças relevantes deste projeto são documentadas neste arquivo.

## [0.1.0] - 2026-12-26

Entrega conjunta da **Fase 0 (Fundação)** e da **Fase 1 (Motor de checks e API)**.

### Adicionado
- **Fundação e infraestrutura (Fase 0):**
  - Estrutura de diretórios (`src/canary/`, `tests/`, `docs/`, `docs/adr/`, `scripts/`), `pyproject.toml` (Python 3.12, layout `src/`) e workflow de CI com `pytest` no GitHub Actions.
  - Docker Compose com duas instâncias PostgreSQL 16 isoladas (`canary-db` e `target-db`), `.env.example` sem credenciais, script de inicialização com usuário somente leitura (`scripts/init-target-db.sql`) e seed jurídico idempotente (`scripts/seed_target_db.sql`) nas camadas `raw`, `staging` e `mart`.
  - Documentação inicial: especificação do MVP (`docs/spec.md`), modelo de dados (`docs/data-model.md`) e ADRs `0001` e `0002`.
- **Banco interno e conector (Fase 1):**
  - Camada de conexão SQLAlchemy 2 + `psycopg` 3 (`src/canary/db.py`), modelos declarativos (`sources`, `monitored_assets`, `checks`, `check_runs`, `incidents`) em `src/canary/models.py` e migração inicial Alembic (`0fc5761c1311`).
  - Contrato `Connector` (`src/canary/connectors/base.py`) e implementação somente leitura `PostgresConnector` (`src/canary/connectors/postgres.py`).
- **Motor de checks, CLI e API (Fase 1):**
  - Schemas Pydantic v2 (`discriminated union`) para 6 tipos de check (`freshness`, `row_count`, `null_rate`, `uniqueness`, `schema`, `sql`), loader seguro com `yaml.safe_load` e `checks.yml` sobre `raw.processos_raw`.
  - Executor síncrono (`run_check`) com separação estrita entre `pass`, `fail` e `error`, e runner concorrente (`run_checks_concurrent`) com `asyncio.Semaphore` por fonte e timeout por check.
  - Camada de persistência e ciclo de vida de incidentes (`src/canary/service.py`) e CLI Typer `canary run --config checks.yml` (`src/canary/cli.py`).
  - API FastAPI (`src/canary/api/`) com `GET /health` público, autenticação `X-API-Key`, CRUD de `/sources`, `/assets` e `/checks`, execução sob demanda em `POST /checks/{id}/run` e histórico paginado/filtrado em `GET /runs`.
  - Suíte com 101 testes unitários/API em memória (`pytest -v`) e 2 testes de integração marcados com `@pytest.mark.integration` contra PostgreSQL real (`tests/test_integration_postgres.py`).
  - ADR `0003` documentando o índice parcial único para incidentes abertos.

### Corrigido
- Serialização de erros de validação (`@model_validator`) como HTTP `422` em `_validate_check_or_422` usando `jsonable_encoder(exc.errors())` em `src/canary/api/app.py`.
- Restrição `UNIQUE` no índice parcial `ix_incidents_open_check_id` (`WHERE status = 'open'`) em `src/canary/models.py` e nova migração Alembic reversível (`2b235b4e16e0`), garantindo unicidade de incidentes abertos no PostgreSQL sem alterar a migração inicial `0fc5761c1311`.

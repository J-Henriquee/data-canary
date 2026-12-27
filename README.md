# Canary

![Canary](docs/assets/banner.png)

**Observabilidade e qualidade de dados: avisa quando o dado quebra, antes de alguém perceber.**

Canary vigia tabelas, acompanha métricas de qualidade ao longo do tempo e abre incidentes quando algo sai do esperado, indicando **o que quebrou, quem é o dono e o que mais é afetado**. É um projeto de estudo e portfólio com foco em confiabilidade de dados, agendamento, estatística e banco de dados.

> **Status:** em desenvolvimento desde 18/12/2026 — **Fases 0 e 1 concluídas (`v0.1.0`)**. A tabela abaixo reflete o estado real do repositório; nada marcado como "Planejada" está implementado.

## O problema

O pipeline roda, o log diz "sucesso" e o dado está errado. Ninguém é avisado. O problema aparece dias depois, quando alguém abre o dashboard e vê receita zero.

**Pipeline verde não quer dizer dado correto.** Exemplos reais:

- uma API muda um campo para `null` e a carga "funciona", com a coluna vazia;
- uma tabela deixa de receber linhas, e nada falha porque "nenhum erro aconteceu";
- uma mudança de schema quebra um dashboard três tabelas depois, e ninguém sabe a origem.

## Status

| Fase | Escopo | Situação |
|---|---|---|
| 0. Fundação | Repositório, dois bancos no Docker, seed jurídico, CI, especificação, modelo de dados e ADRs | **Concluída** |
| 1. Motor de checks e API | Modelos SQLAlchemy 2 + Alembic, `PostgresConnector` RO, 6 checks em YAML, executor concorrente, CLI Typer, API FastAPI e testes | **Concluída** |
| 2. Agendador | Execução idempotente, trava de líder, retry, métricas e logs | Planejada |
| 3. Baselines estatísticos | Detectores (limite fixo, MAD, sazonal) e backtest | Planejada |
| 4. Lineage e incidentes | Raio de impacto, agrupamento, ciclo de vida do incidente, alertas | Planejada |
| 5. Banco de dados | Índices, particionamento e benchmark com dezenas de milhões de linhas | Planejada |
| 6. Injeção de falhas | Gerador de falhas e medição de precisão, recall e tempo até detectar | Planejada |
| 7. Agente de triagem | Agente somente leitura para propor a causa provável (opcional) | Planejada |

## Como funciona

Visão da arquitetura alvo do projeto (as camadas de agendamento, detectores estatísticos, lineage e alertas entram nas fases 2 a 4):

```mermaid
flowchart LR
    SRC[("Fontes<br/>Postgres, Parquet")]
    EX["Executor<br/>asyncio"]
    SCH["Agendador<br/>APScheduler + advisory lock"]
    DB[("Postgres do Canary<br/>séries temporais")]
    DET["Detectores<br/>fixo · MAD · sazonal"]
    LIN["Lineage<br/>raio de impacto"]
    INC["Incidentes"]
    AL["Alertas<br/>Slack / Telegram"]
    API["API FastAPI<br/>e /metrics"]

    SCH --> EX
    SRC --> EX
    EX --> DB
    DB --> DET
    DET --> INC
    LIN --> INC
    INC --> AL
    INC --> API
```

*Exemplo conceitual do objetivo final:* a tabela `orders` costuma receber cerca de 300 linhas por dia e hoje recebeu 0. O check de volume falha contra o baseline, e o de frescor também. O lineage mostra que `fact_vendas` e um dashboard dependem dela. O alerta diz: *"orders sem dados há 26 h; impacta fact_vendas e o dashboard de vendas; dono: fulano"*.

Na prática, o ambiente local atual usa um domínio jurídico sintético no `target-db` com três camadas (`raw.processos_raw`, `staging.processos_stg` e `mart.processos_diario_tribunal`) e os 6 tipos de check declarativos já operacionais em [`checks.yml`](checks.yml).

## Stack

### Implementado (Fases 0 e 1)

| Camada | Ferramentas |
|---|---|
| Linguagem | Python 3.12 |
| Banco de dados | PostgreSQL 16 (Docker Compose — `canary-db` e `target-db`) |
| ORM, driver e migrações | SQLAlchemy 2, psycopg 3 (`psycopg[binary]`), Alembic |
| Validação e configuração | Pydantic v2, `pydantic-settings`, PyYAML |
| CLI | Typer (`canary`) |
| API | FastAPI, `uvicorn[standard]` |
| Testes e CI | `pytest`, `httpx`, GitHub Actions |

### Planejado (Fases 2 a 7)

| Camada | Ferramentas |
|---|---|
| Agendamento (fase 2) | APScheduler |
| Observabilidade (fase 2) | `prometheus_client`, logs JSON |
| Perfilamento de arquivos | DuckDB |
| Agente de triagem (fase 7) | LangGraph |

## Como executar

Nenhuma credencial é versionada: o projeto usa `.env` (fora do Git) e [`.env.example`](.env.example) apenas com os nomes das variáveis.

### 1. Ambiente Python e `.env`

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env
```

Preencha o `.env` com credenciais locais, portas distintas para `CANARY_DB_PORT` e `TARGET_DB_PORT` (ex.: `5432` e `5433`) e uma chave local em `CANARY_API_KEY` (usada pela API FastAPI).

### 2. Subir os dois bancos e aplicar o seed jurídico no `target-db`

```bash
docker compose up -d
docker compose ps
```

Aguarde ambos os serviços ficarem `healthy` e execute o seed idempotente em [`scripts/seed_target_db.sql`](scripts/seed_target_db.sql), que cria e popula `raw.processos_raw` (308 linhas com 8 duplicatas e 3 nulos controlados em `tribunal`), `staging.processos_stg` (297 linhas) e `mart.processos_diario_tribunal` (~120 linhas):

```bash
docker compose exec -T target-db sh -c 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"' < scripts/seed_target_db.sql
```

### 3. Aplicar as migrações no `canary-db`

```bash
.venv/bin/alembic upgrade head
```

### 4. Executar os checks pela CLI

```bash
.venv/bin/canary run --config checks.yml
echo "exit_code=$?"
```

Exemplo de saída contra o seed inicial (os 2 `fail` são esperados porque o seed injeta propositalmente 8 duplicatas de `numero_processo` e 3 nulos em `tribunal` na tabela `raw.processos_raw`):

```text
[PASS ] raw_processos_freshness (freshness) | val=0.2833 | 4.12ms | Dado atualizado há 0.28h (limite 24.00h)
[PASS ] raw_processos_row_count (row_count) | val=308 | 2.45ms | 308 linhas dentro do esperado
[PASS ] raw_processos_tribunal_null_rate (null_rate) | val=0.974 | 3.01ms | 0.97% de nulos em tribunal dentro do limite 5.00%
[FAIL ] raw_processos_numero_uniqueness (uniqueness) | val=8 | 3.60ms | 8 duplicados em numero_processo acima do máximo 0
[PASS ] raw_processos_schema (schema) | val=ok | 5.18ms | Schema compatível (4 colunas verificadas)
[FAIL ] raw_processos_tribunal_nulo_sql (sql) | val=3.0 | 2.10ms | Valor 3.0 acima do máximo 0.0

Resumo: 6 checks | pass=4 | fail=2 | error=0
exit_code=1
```

A CLI retorna `exit_code=0` quando todos os checks passam e `exit_code=1` quando ocorre qualquer `fail`, `error` ou falha de leitura/validação do YAML.

### 5. Subir a API FastAPI

```bash
.venv/bin/uvicorn canary.api:app --reload
```

- **Healthcheck público (sem API key):** retorna HTTP `200` quando ambos os bancos respondem a `SELECT 1`, ou `503` se algum falhar:
  ```bash
  curl -i http://127.0.0.1:8000/health
  ```
- **Swagger UI:** http://127.0.0.1:8000/docs — os endpoints `/sources`, `/assets`, `/checks`, `/checks/{id}/run` e `/runs` exigem o header `X-API-Key` igual ao valor definido em `CANARY_API_KEY` no `.env` (clique em **Authorize** no `/docs` para enviar o header).

### 6. Rodar os testes

- **Suíte em memória (padrão local e CI, sem Docker — 101 testes):**
  ```bash
  .venv/bin/pytest -v
  ```
- **Testes de integração contra os containers PostgreSQL reais (2 testes; requer Docker, seed e `alembic upgrade head`):**
  ```bash
  .venv/bin/pytest -v -m integration
  ```

## Decisões técnicas

Documentação de especificação em [`docs/spec.md`](docs/spec.md), modelo de dados em [`docs/data-model.md`](docs/data-model.md) e histórico de entregas em [`CHANGELOG.md`](CHANGELOG.md).

As decisões arquiteturais ficam registradas em `docs/adr/`:

- [ADR-0001: Isolamento entre canary-db e target-db em duas instâncias PostgreSQL](docs/adr/0001-isolamento-dois-bancos.md) — separa o banco interno de observabilidade e o banco monitorado em duas instâncias Postgres 16 por isolamento operacional, de credenciais e de falhas.
- [ADR-0002: Usuário somente leitura dedicado para o target-db](docs/adr/0002-usuario-somente-leitura-target-db.md) — autentica o Canary no banco alvo com uma role dedicada somente leitura (`TARGET_DB_RO_USER`) e `ALTER DEFAULT PRIVILEGES`, protegendo o alvo no nível do SGBD.
- [ADR-0003: Índice parcial único para incidentes abertos por check](docs/adr/0003-indice-parcial-unico-incidentes-abertos.md) — impõe unicidade de incidentes abertos no PostgreSQL via índice parcial `UNIQUE` (`WHERE status = 'open'`), evitando duplicidade sob concorrência sem bloquear o histórico de incidentes resolvidos.

## Limitações conhecidas

- **Cancelamento de queries lentas em threads síncronas:** `asyncio.wait_for` sobre `asyncio.to_thread` libera o loop do Canary e registra `CheckResult(status="error")` ao estourar o timeout, mas o Python não interrompe à força uma thread bloqueada em I/O — a consulta no PostgreSQL só é cancelada no servidor quando `statement_timeout` for configurado na conexão ou na role somente leitura.
- **Fonte fixa na execução via API:** `POST /checks/{id}/run` executa atualmente apenas fontes cuja `connection_ref` seja `"TARGET_DB_RO_URL"`, bloqueando leitura arbitrária de variáveis de ambiente.
- **Execução ainda manual:** os checks são disparados manualmente via CLI (`canary run`) ou API (`POST /checks/{id}/run`); o agendador recorrente com idempotência e trava de líder entra na Fase 2.

## Licença

A definir.

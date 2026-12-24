# Modelo de Dados Inicial (Fase 0)

Proposta mínima das tabelas do `canary-db` (observabilidade) e do `target-db` (domínio jurídico sintético usado para simular pipelines nas camadas `raw`, `staging` e `mart`).

---

## 1. `canary-db` (banco interno do Canary)

### `sources`
> Cadastra cada fonte de dados monitorada pelo Canary, mantendo apenas uma referência lógica de conexão (sem senhas em texto puro).

| Coluna | Tipo | Chave / Restrição |
|---|---|---|
| `id` | `BIGINT` | `PK` (identity) |
| `name` | `TEXT` | `NOT NULL`, `UNIQUE` |
| `source_type` | `TEXT` | `NOT NULL` (ex.: `postgres`) |
| `connection_ref` | `TEXT` | `NOT NULL` (referência de configuração sem senha em texto puro) |
| `is_active` | `BOOLEAN` | `NOT NULL`, default `TRUE` |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL`, default `NOW()` |

### `monitored_assets`
> Cadastra cada tabela monitorada pertencente a uma fonte (`sources` 1:N), identificando sua localização, dono e status de monitoramento.

| Coluna | Tipo | Chave / Restrição |
|---|---|---|
| `id` | `BIGINT` | `PK` (identity) |
| `source_id` | `BIGINT` | `FK -> sources(id)`, `NOT NULL` |
| `schema_name` | `TEXT` | `NOT NULL`, `UNIQUE (source_id, schema_name, table_name)` |
| `table_name` | `TEXT` | `NOT NULL`, `UNIQUE (source_id, schema_name, table_name)` |
| `owner` | `TEXT` | `NOT NULL` |
| `is_active` | `BOOLEAN` | `NOT NULL`, default `TRUE` |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL`, default `NOW()` |

### `checks`
> Define cada regra de qualidade configurada para um ativo (`freshness`, `row_count`, `null_rate`, `uniqueness`, `schema`, `sql`) e seus parâmetros de avaliação.

| Coluna | Tipo | Chave / Restrição |
|---|---|---|
| `id` | `BIGINT` | `PK` (identity) |
| `asset_id` | `BIGINT` | `FK -> monitored_assets(id)`, `NOT NULL` |
| `name` | `TEXT` | `NOT NULL`, `UNIQUE (asset_id, name)` |
| `check_type` | `TEXT` | `NOT NULL` (`freshness`, `row_count`, `null_rate`, `uniqueness`, `schema`, `sql`) |
| `column_name` | `TEXT` | `NULL` (obrigatória para `freshness`, `null_rate`, `uniqueness`) |
| `params` | `JSONB` | `NOT NULL`, default `'{}'` (limiares, janela da baseline) |
| `schedule` | `TEXT` | `NOT NULL` (intervalo ou expressão cron) |
| `is_active` | `BOOLEAN` | `NOT NULL`, default `TRUE` |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL`, default `NOW()` |

### `check_runs`
> Armazena a série temporal de cada execução de check, incluindo a métrica coletada, a referência da baseline e o resultado obtido.

| Coluna | Tipo | Chave / Restrição |
|---|---|---|
| `id` | `BIGINT` | `PK` (identity) |
| `check_id` | `BIGINT` | `FK -> checks(id)`, `NOT NULL` |
| `executed_at` | `TIMESTAMPTZ` | `NOT NULL` |
| `status` | `TEXT` | `NOT NULL` (`ok`, `warn`, `fail`, `error`) |
| `metric_value` | `DOUBLE PRECISION` | `NULL` |
| `baseline_value` | `DOUBLE PRECISION` | `NULL` |
| `duration_ms` | `INTEGER` | `NOT NULL` |
| `details` | `JSONB` | `NULL` (mensagem de erro ou contexto da avaliação) |

- **Índice principal previsto:** `(check_id, executed_at DESC)` para leitura rápida de histórico e cálculo de baseline.

### `incidents`
> Registra e acompanha o ciclo de vida das anomalias detectadas a partir de falhas em `check_runs`, evitando alertas duplicados sem histórico.

| Coluna | Tipo | Chave / Restrição |
|---|---|---|
| `id` | `BIGINT` | `PK` (identity) |
| `asset_id` | `BIGINT` | `FK -> monitored_assets(id)`, `NOT NULL` |
| `check_id` | `BIGINT` | `FK -> checks(id)`, `NOT NULL` |
| `trigger_run_id` | `BIGINT` | `FK -> check_runs(id)`, `NOT NULL` |
| `status` | `TEXT` | `NOT NULL` (`open`, `acknowledged`, `resolved`) |
| `severity` | `TEXT` | `NOT NULL` (`warning`, `critical`) |
| `summary` | `TEXT` | `NOT NULL` |
| `opened_at` | `TIMESTAMPTZ` | `NOT NULL` |
| `resolved_at` | `TIMESTAMPTZ` | `NULL` |

- **Índice principal previsto:** índice parcial em `(check_id)` onde `status = 'open'` para localizar rapidamente incidentes ativos.

---

## 2. `target-db` (domínio jurídico sintético)

As tabelas abaixo vivem nos schemas criados em [`scripts/init-target-db.sql`](../scripts/init-target-db.sql) (`raw`, `staging` e `mart`) e simulam um fluxo completo de dados jurídicos (`raw -> staging -> mart`).

### `raw.processos_raw`
> Guarda os registros brutos de processos jurídicos exatamente como chegam da extração, preservando falhas reais (nulos, duplicados e textos sem tipagem) e o instante de ingestão.

| Coluna | Tipo | Chave / Restrição |
|---|---|---|
| `ingestion_id` | `BIGINT` | `PK` (identity) |
| `numero_processo` | `TEXT` | `NULL` (permite simular falhas de origem) |
| `tribunal` | `TEXT` | `NULL` |
| `classe` | `TEXT` | `NULL` |
| `data_distribuicao` | `TEXT` | `NULL` |
| `valor_causa` | `TEXT` | `NULL` |
| `status` | `TEXT` | `NULL` |
| `payload` | `JSONB` | `NULL` |
| `ingested_at` | `TIMESTAMPTZ` | `NOT NULL`, default `NOW()` |

### `staging.processos_stg`
> Mantém os processos jurídicos limpos, tipados, padronizados e deduplicados a partir da camada `raw`, prontos para consumo analítico.

| Coluna | Tipo | Chave / Restrição |
|---|---|---|
| `numero_processo` | `TEXT` | `PK` |
| `tribunal` | `TEXT` | `NOT NULL` (sigla padronizada, ex.: `TJSP`, `TJRJ`) |
| `classe` | `TEXT` | `NOT NULL` |
| `data_distribuicao` | `DATE` | `NOT NULL` |
| `valor_causa` | `NUMERIC(14, 2)` | `NULL` |
| `status` | `TEXT` | `NOT NULL` |
| `source_ingested_at` | `TIMESTAMPTZ` | `NOT NULL` |
| `processed_at` | `TIMESTAMPTZ` | `NOT NULL`, default `NOW()` |

### `mart.processos_diario_tribunal`
> Consolida os indicadores diários de processos por tribunal para consumo direto em dashboards e relatórios.

| Coluna | Tipo | Chave / Restrição |
|---|---|---|
| `data_referencia` | `DATE` | `PK (data_referencia, tribunal)` |
| `tribunal` | `TEXT` | `PK (data_referencia, tribunal)` |
| `total_processos` | `INTEGER` | `NOT NULL` |
| `processos_ativos` | `INTEGER` | `NOT NULL` |
| `valor_causa_total` | `NUMERIC(16, 2)` | `NOT NULL` |
| `updated_at` | `TIMESTAMPTZ` | `NOT NULL`, default `NOW()` |

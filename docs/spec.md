# Especificação do Canary (MVP)

## 1. Problema

Pipelines de dados frequentemente terminam com status "verde" (sem exceções no orquestrador), mas entregam dados quebrados em alguma etapa entre a extração e o carregamento:

- tabelas vazias ou com queda brusca de volume;
- cargas atrasadas sem alerta de erro;
- registros duplicados ou colunas críticas preenchidas com `NULL`;
- valores fora do padrão esperado.

Sem observabilidade dedicada, essas falhas passam despercebidas na execução e só aparecem no dia seguinte, quando alguém abre um dashboard ou relatório com números inconsistentes.

## 2. Solução no MVP

O Canary monitora tabelas do banco alvo (`target-db`) de forma contínua e independente:

1. **Coleta de métricas ao longo do tempo:** executa checks periódicos somente leitura contra o `target-db` e armazena os resultados como séries temporais no banco interno (`canary-db`).
2. **Comparação com baseline histórica:** avalia cada medição atual em relação ao histórico recente da própria métrica (ou a limiares configurados), detectando desvios relevantes.
3. **Registro e exposição de incidentes:** quando um check falha, registra o incidente no `canary-db` e expõe o estado do sistema via API **FastAPI** e métricas **Prometheus** (`/metrics`).

## 3. Checks iniciais do MVP

| Check | O que verifica | Exemplo de falha detectada |
|---|---|---|
| **Volume** | Quantidade de linhas na tabela (ou variação em relação ao histórico) | Carga rodou sem erro, mas inseriu `0` linhas |
| **Freshness** | Idade do registro mais recente (`MAX(timestamp)`) | Tabela parou de atualizar há mais tempo que o esperado |
| **Nulos** | Contagem ou proporção de `NULL` em colunas críticas | Campo obrigatório passou a vir vazio após mudança na origem |
| **Duplicados** | Unicidade de uma chave ou combinação de colunas | Reprocessamento duplicou registros antes do carregamento |

## 4. Fora de escopo no MVP (roadmap futuro)

Os itens abaixo são intencionalmente adiados para fases posteriores para manter o MVP enxuto e verificável:

- **Notificações externas:** envio de alertas via Telegram, e-mail ou Slack.
- **Interface web complexa:** dashboards ou painéis administrativos próprios (no MVP, o consumo é via FastAPI e `/metrics`).
- **Múltiplos conectores além de PostgreSQL:** leitura de Parquet/DuckDB, data warehouses em nuvem ou APIs externas.
- **Camada de agente LLM / LangGraph:** agente somente leitura para triagem e hipótese de causa raiz (previsto apenas como fase opcional futura).

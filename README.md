# Canary

![Canary](docs/assets/banner.png)

**Observabilidade e qualidade de dados: avisa quando o dado quebra, antes de alguém perceber.**

Canary vigia tabelas, aprende o comportamento normal de cada uma e abre um incidente quando algo sai do normal, dizendo **o que quebrou, quem é o dono e o que mais é afetado**. É um projeto de estudo e portfólio, com foco em confiabilidade de dados, agendamento, estatística e banco de dados.

> **Status:** em desenvolvimento desde 18/12/2026. A tabela abaixo mostra o que existe de fato. Nada marcado como "Planejada" está implementado.

## O problema

O pipeline roda, o log diz "sucesso" e o dado está errado. Ninguém é avisado. O problema aparece dias depois, quando alguém abre o dashboard e vê receita zero.

**Pipeline verde não quer dizer dado correto.** Exemplos reais:

- uma API muda um campo para `null` e a carga "funciona", com a coluna vazia;
- uma tabela deixa de receber linhas, e nada falha porque "nenhum erro aconteceu";
- uma mudança de schema quebra um dashboard três tabelas depois, e ninguém sabe a origem.

## Status

| Fase | Escopo | Situação |
|---|---|---|
| 0. Fundação | Repositório, dois bancos no Docker, CI, especificação e modelo de dados | Planejada |
| 1. Motor de checks e API | Checks em YAML (frescor, volume, nulos, unicidade, schema, SQL livre), executor concorrente, API | Planejada |
| 2. Agendador | Execução idempotente, trava de líder, retry, métricas e logs | Planejada |
| 3. Baselines estatísticos | Detectores (limite fixo, MAD, sazonal) e backtest | Planejada |
| 4. Lineage e incidentes | Raio de impacto, agrupamento, ciclo de vida do incidente, alertas | Planejada |
| 5. Banco de dados | Índices, particionamento e benchmark com dezenas de milhões de linhas | Planejada |
| 6. Injeção de falhas | Gerador de falhas e medição de precisão, recall e tempo até detectar | Planejada |
| 7. Agente de triagem | Agente somente leitura para propor a causa provável (opcional) | Planejada |

## Como funciona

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

Exemplo do que o sistema deve fazer: a tabela `orders` costuma receber cerca de 300 linhas por dia e hoje recebeu 0. O check de volume falha contra o baseline, e o de frescor também. O lineage mostra que `fact_vendas` e um dashboard dependem dela. O alerta diz: *"orders sem dados há 26 h; impacta fact_vendas e o dashboard de vendas; dono: fulano"*.

## Stack

| Camada | Ferramenta |
|---|---|
| Linguagem | Python 3.12 |
| API | FastAPI, Pydantic |
| Banco | PostgreSQL 16 (Docker) |
| ORM e migrações | SQLAlchemy 2, Alembic |
| Agendamento | APScheduler |
| Perfilamento de arquivos | DuckDB |
| Observabilidade | prometheus_client, logs JSON |
| Qualidade | pytest, GitHub Actions |
| Planejado | LangGraph (fase 7) |

## Como executar

Em construção. As instruções serão preenchidas na fase 1, quando houver algo para rodar. Nenhuma credencial é versionada: o projeto usa `.env` (fora do Git) e um `.env.example` com as variáveis sem valores.

## Decisões técnicas

As decisões ficam registradas em `docs/adr/` (uma por arquivo, com o porquê). Serão linkadas aqui conforme forem escritas.

## Como uso IA neste projeto (e como não uso)

Uso um agente de código (Antigravity) como acelerador. Ele não decide a arquitetura e não escreve, sozinho, o que eu preciso saber defender.

**Como uso:**
- **Eu escrevo o desenho:** modelo de dados, contratos da API e interfaces. Peço à IA duas opções com trade-offs, escolho e registro o porquê em um ADR.
- **Teste primeiro:** o teste é o contrato do comportamento; só depois peço o código.
- **Explicar de volta:** após cada trecho gerado, o agente me faz perguntas sobre ele. Se eu não sei responder, não faço commit.
- **Exercício de quebra:** peço ao agente que introduza um bug para eu achar, para treinar leitura de código.
- **Commits pequenos**, e quando um trecho substancial foi gerado por IA, o commit diz isso.
- **Defesa técnica ao fim de cada fase:** perguntas sobre o que construí, com critério de 2 de 3 acertos.

**Como não uso:**
- Não aceito código que não consigo explicar linha a linha.
- Não delego arquitetura, modelo de dados, agendador, máquina de estados de incidentes nem os detectores estatísticos. Esses eu escrevo à mão.
- Não coloco credenciais nem dados reais em prompts, e não deixo o agente rodar comandos destrutivos sem revisão.
- Não invento números: todo resultado de benchmark vem de uma execução reproduzível.

## Limitações conhecidas

Serão listadas aqui ao longo do desenvolvimento, com o que foi medido e o que ainda falha.

## Licença

A definir.
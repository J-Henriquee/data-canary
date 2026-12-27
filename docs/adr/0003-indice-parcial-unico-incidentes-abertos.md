# ADR-0003: Índice parcial único para incidentes abertos por check

- **Status:** Aceita
- **Data:** 2026-12-26

## Contexto

Em `src/canary/service.py`, a função `record_check_result` verifica se já existe um incidente com `status = 'open'` para o `check_id` antes de inserir um novo incidente em caso de `fail`. Essa checagem em Python (`SELECT` seguido de `INSERT`) funciona em execução sequencial, mas é vulnerável a *race condition* (TOCTOU) sob concorrência — por exemplo, dois disparos simultâneos via API/CLI ou múltiplos workers no agendador da Fase 2 poderiam abrir dois incidentes abertos para o mesmo check.

Na migração inicial (`0fc5761c1311`), o índice parcial `ix_incidents_open_check_id` (`WHERE status = 'open'`) foi criado com `unique=False`, acelerando buscas de incidentes ativos sem impedir duplicidade no banco.

## Opções consideradas e trade-offs

### Opção 1: Manter apenas a checagem na aplicação (ou usar lock explícito em Python/SQL)
- **Prós:** Não exige nova migração no esquema do banco.
- **Contras:** A checagem em Python continua sujeita a *race condition* entre transações concorrentes; locks explícitos acoplam toda nova via de escrita (CLI, API, agendador) a seguir exatamente o mesmo protocolo de travamento.

### Opção 2: Índice parcial `UNIQUE` (`WHERE status = 'open'`) via nova migração Alembic
- **Prós:** Garantia imposta diretamente pelo PostgreSQL para qualquer cliente ou processo concorrente; permite múltiplos incidentes históricos com `status = 'resolved'` para o mesmo `check_id`, bloqueando apenas dois registros simultâneos com `status = 'open'`; preserva a imutabilidade da migração inicial `0fc5761c1311` já aplicada ao criar uma migração incremental reversível (`2b235b4e16e0`).
- **Contras:** Exige manter uma migração adicional no histórico do Alembic e, em cenários futuros de escrita concorrente pesada, a aplicação deverá tratar eventual `IntegrityError` (ou usar `INSERT ... ON CONFLICT`).

## Decisão

Escolhemos a **Opção 2: alterar `ix_incidents_open_check_id` para `unique=True` em `src/canary/models.py` e aplicar a mudança via nova migração Alembic (`2b235b4e16e0_make_open_incident_check_index_unique.py`)**, sem reescrever a migração inicial `0fc5761c1311`.

A invariante "no máximo um incidente aberto por check" é uma regra de integridade crítica do domínio e deve ser protegida no SGBD, não apenas na camada de aplicação.

## Consequências

- **Fica mais fácil:** garantir unicidade de incidentes abertos entre CLI, API e o futuro agendador concorrente; validar essa restrição diretamente nos testes de integração contra PostgreSQL real.
- **Fica mais difícil:** evoluções futuras de código que abram incidentes concorrentemente precisarão tratar `IntegrityError` caso duas transações colidam no mesmo instante.
- **Riscos e limitações aceitos:** o índice parcial depende do filtro `status = 'open'`; novos estados que também devam ser mutuamente exclusivos (se forem criados na máquina de estados da Fase 4, ex.: `acknowledged`) exigirão atualizar o predicado do índice em uma migração futura.

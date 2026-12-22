# ADR-0002: Usuário somente leitura dedicado para o target-db

- **Status:** Aceita
- **Data:** 2026-12-21

## Contexto

O Canary executa consultas periódicas contra os schemas `raw`, `staging` e `mart` do `target-db`. Nas fases seguintes, também executará checks de SQL customizado e, opcionalmente, consultas propostas por um agente de triagem baseado em LLM (Fase 7). Precisamos definir com qual nível de privilégio o Canary se autentica no `target-db`.

## Opções consideradas e trade-offs

### Opção 1: Usar o usuário dono (`TARGET_DB_USER`) e validar leitura apenas na aplicação
- **Prós:** Dispensa script de inicialização de permissões e reduz o número de variáveis no `.env`.
- **Contras:** Depende exclusivamente de filtros na aplicação (frágeis contra bugs, funções com efeito colateral, CTEs modificadoras ou queries geradas incorretamente por agentes de IA); viola o princípio do menor privilégio e permite escrita ou `DROP`/`DELETE` acidental no banco monitorado.

### Opção 2: Role dedicada somente leitura (`TARGET_DB_RO_USER`) com `ALTER DEFAULT PRIVILEGES`
- **Prós:** Restrição garantida pelo próprio PostgreSQL (defesa em profundidade); impede qualquer alteração de dados ou schema mesmo em caso de bug no motor de checks, erro em SQL livre ou consulta indevida gerada por agente de IA; `ALTER DEFAULT PRIVILEGES` concede `SELECT` automaticamente em tabelas futuras criadas pelo dono nos schemas `raw`, `staging` e `mart`.
- **Contras:** Exige credenciais adicionais no `.env` (`TARGET_DB_RO_USER` e `TARGET_DB_RO_PASSWORD`) e manutenção do script `scripts/init-target-db.sql`; o `ALTER DEFAULT PRIVILEGES` vale apenas para objetos criados pela role definida em `FOR ROLE`.

## Decisão

Escolhemos a **Opção 2: role dedicada somente leitura (`TARGET_DB_RO_USER`) configurada via `scripts/init-target-db.sql` com `GRANT SELECT` e `ALTER DEFAULT PRIVILEGES`**.

A garantia de que o observador nunca modifica o banco monitorado deve estar no SGBD, e não apenas em convenções ou validações de texto na aplicação. Isso protege o `target-db` tanto contra bugs do próprio Canary quanto contra futuras queries geradas por agentes de IA.

## Consequências

- **Fica mais fácil:** auditar e demonstrar segurança de acesso ao banco alvo; habilitar checks de SQL livre e triagem automatizada com risco controlado de corrupção de dados.
- **Fica mais difícil:** se uma nova role diferente de `TARGET_DB_USER` passar a criar tabelas ou se novos schemas forem adicionados ao `target-db`, será necessário atualizar os `GRANT` e `ALTER DEFAULT PRIVILEGES`; alterações no `init-target-db.sql` só rodam automaticamente em volumes novos.
- **Riscos e limitações aceitos:** permissão somente leitura bloqueia escrita, mas não impede sozinha consultas `SELECT` pesadas ou lentas — limites como `statement_timeout` deverão ser configurados nas próximas fases.

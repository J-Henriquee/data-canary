# ADR-0001: Isolamento entre canary-db e target-db em duas instâncias PostgreSQL

- **Status:** Aceita
- **Data:** 2026-12-21

## Contexto

O Canary precisa armazenar seu próprio estado operacional (ativos monitorados, regras, séries temporais de métricas e incidentes) enquanto executa consultas de verificação sobre um banco de dados monitorado. Precisamos definir se esses dois papéis compartilham a mesma instância PostgreSQL ou operam em duas instâncias separadas no ambiente de desenvolvimento e testes.

A questão aqui é estritamente de **isolamento operacional, de credenciais e de falhas** — não se trata de modelagem dimensional (star/snowflake) nem de otimização de `JOIN`.

## Opções consideradas e trade-offs

### Opção 1: Uma única instância PostgreSQL (bancos ou schemas separados)
- **Prós:** Menor consumo de memória e CPU no ambiente local; menos variáveis de ambiente e configuração mais curta no `docker-compose.yml`.
- **Contras:** Compartilha recursos (conexões, disco, CPU, memória) entre o observador e o observado; uma indisponibilidade ou sobrecarga no banco alvo derruba também o sistema de observabilidade; reduz o realismo arquitetural e aumenta a chance de acoplamento acidental de credenciais ou consultas entre os dois mundos.

### Opção 2: Duas instâncias PostgreSQL 16 separadas (`canary-db` e `target-db`)
- **Prós:** Isolamento completo de falhas (se o `target-db` cair ou travar, o `canary-db` continua disponível para registrar o erro e abrir incidente); separação explícita de credenciais, portas, volumes e permissões; reproduz fielmente o cenário real de produção, em que a ferramenta de observabilidade é externa ao banco vigiado.
- **Contras:** Dois containers e dois volumes nomeados para manter no `docker-compose.yml`; duas configurações de conexão distintas no `.env` e na aplicação (`Settings`).

## Decisão

Escolhemos a **Opção 2: duas instâncias PostgreSQL 16 separadas (`canary-db` e `target-db`)**.

O principal objetivo do Canary é detectar falhas no banco monitorado mesmo quando o ambiente alvo está degradado ou indisponível. Separar as instâncias garante fronteira clara de responsabilidade, credenciais independentes e isolamento de falhas desde a Fase 0 — sem misturar o estado do observador com os dados observados.

## Consequências

- **Fica mais fácil:** simular quedas ou lentidão no `target-db` sem afetar o `canary-db`; aplicar políticas de acesso distintas por banco; evoluir o projeto para múltiplos conectores no futuro.
- **Fica mais difícil:** gerenciar duas portas no host e dois pools de conexão; não há `JOIN` SQL direto entre tabelas de negócio e tabelas de observabilidade (o que é intencional para manter o desacoplamento).
- **Riscos e limitações aceitos:** pequeno acréscimo de uso de memória e disco no ambiente local com Docker Compose para manter duas instâncias PostgreSQL rodando em paralelo.

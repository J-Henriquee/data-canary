-- Executado automaticamente pelo PostgreSQL na primeira inicialização do volume
-- Lê variáveis de ambiente injetadas no container via docker-compose.yml (.env)
\getenv target_db POSTGRES_DB
\getenv owner_user POSTGRES_USER
\getenv ro_user TARGET_DB_RO_USER
\getenv ro_password TARGET_DB_RO_PASSWORD

-- Schemas do banco alvo monitorado
CREATE SCHEMA IF NOT EXISTS raw;
CREATE SCHEMA IF NOT EXISTS staging;
CREATE SCHEMA IF NOT EXISTS mart;

-- Usuário somente leitura (sem privilégio de escrita)
CREATE ROLE :"ro_user" LOGIN PASSWORD :'ro_password';

-- Permissões no banco e nos schemas
REVOKE ALL ON DATABASE :"target_db" FROM PUBLIC;
GRANT CONNECT ON DATABASE :"target_db" TO :"ro_user";

GRANT USAGE ON SCHEMA raw, staging, mart TO :"ro_user";
GRANT SELECT ON ALL TABLES IN SCHEMA raw, staging, mart TO :"ro_user";

-- Privilégios padrão para tabelas/views criadas futuramente pelo usuário dono
ALTER DEFAULT PRIVILEGES FOR ROLE :"owner_user" IN SCHEMA raw
    GRANT SELECT ON TABLES TO :"ro_user";

ALTER DEFAULT PRIVILEGES FOR ROLE :"owner_user" IN SCHEMA staging
    GRANT SELECT ON TABLES TO :"ro_user";

ALTER DEFAULT PRIVILEGES FOR ROLE :"owner_user" IN SCHEMA mart
    GRANT SELECT ON TABLES TO :"ro_user";

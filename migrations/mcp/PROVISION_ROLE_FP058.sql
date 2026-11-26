-- FP058 role provisioning template. Run ONLY in the disposable test project.
-- Replace the password placeholder locally before running. Never commit or
-- share the completed file. Use a unique, randomly generated password.
-- Supabase supports custom PostgreSQL login roles; keep this role standalone.

CREATE ROLE kaivor_mcp
    LOGIN
    NOINHERIT
    NOSUPERUSER
    NOCREATEDB
    NOCREATEROLE
    NOREPLICATION
    NOBYPASSRLS
    CONNECTION LIMIT 5
    PASSWORD 'REPLACE_WITH_A_UNIQUE_RANDOM_PASSWORD';

-- Run migrations/mcp/001_agent_tasks.sql after creating this role.
-- Do not grant membership in postgres, service_role, anon, authenticated,
-- pg_read_all_data, pg_write_all_data, or any other broad-privilege role.

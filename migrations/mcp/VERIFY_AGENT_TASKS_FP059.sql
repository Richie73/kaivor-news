-- FP059 read-only verification. Connect as kaivor_mcp over TLS.
-- Every expected result is documented below; this script changes no data.

SELECT current_database() AS database_name,
       current_user AS connected_role,
       current_user = 'kaivor_mcp' AS correct_runtime_role,
       current_setting('ssl') AS server_ssl_enabled,
       COALESCE((SELECT ssl FROM pg_stat_ssl WHERE pid = pg_backend_pid()), false) AS this_connection_uses_tls;

SELECT rolname, rolcanlogin, rolsuper, rolcreatedb, rolcreaterole,
       rolreplication, rolbypassrls, rolinherit, rolconnlimit
FROM pg_roles
WHERE rolname = current_user;

SELECT to_regclass('public.agent_tasks') IS NOT NULL AS task_table_exists,
       has_schema_privilege(current_user, 'public', 'USAGE') AS schema_usage,
       has_schema_privilege(current_user, 'public', 'CREATE') AS schema_create,
       has_table_privilege(current_user, 'public.agent_tasks', 'SELECT') AS can_select,
       has_table_privilege(current_user, 'public.agent_tasks', 'INSERT') AS can_insert,
       has_table_privilege(current_user, 'public.agent_tasks', 'UPDATE') AS can_update,
       has_table_privilege(current_user, 'public.agent_tasks', 'DELETE') AS can_delete,
       has_table_privilege(current_user, 'public.agent_tasks', 'TRUNCATE') AS can_truncate,
       has_table_privilege(current_user, 'public.agent_tasks', 'REFERENCES') AS can_references,
       has_table_privilege(current_user, 'public.agent_tasks', 'TRIGGER') AS can_trigger;

SELECT c.relrowsecurity AS rls_enabled,
       c.relforcerowsecurity AS force_rls_enabled,
       EXISTS (
           SELECT 1 FROM pg_policies p
           WHERE p.schemaname = 'public'
             AND p.tablename = 'agent_tasks'
             AND p.policyname = 'kaivor_mcp_task_access'
             AND p.roles @> ARRAY[current_user]::name[]
             AND p.cmd = 'ALL'
             AND p.qual = 'true'
             AND p.with_check = 'true'
       ) AS expected_runtime_policy_exists
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'public' AND c.relname = 'agent_tasks';

-- Existing Reading tables must remain inaccessible to the MCP runtime role.
WITH reading_tables(table_name) AS (
    VALUES ('reading_books'), ('reading_lists'), ('reading_list_items'),
           ('reading_notes'), ('reading_progress')
)
SELECT table_name,
       to_regclass('public.' || table_name) IS NOT NULL AS table_exists,
       CASE WHEN to_regclass('public.' || table_name) IS NULL THEN false
            ELSE has_table_privilege(current_user, to_regclass('public.' || table_name), 'SELECT') END AS can_select,
       CASE WHEN to_regclass('public.' || table_name) IS NULL THEN false
            ELSE has_table_privilege(current_user, to_regclass('public.' || table_name), 'INSERT') END AS can_insert,
       CASE WHEN to_regclass('public.' || table_name) IS NULL THEN false
            ELSE has_table_privilege(current_user, to_regclass('public.' || table_name), 'UPDATE') END AS can_update,
       CASE WHEN to_regclass('public.' || table_name) IS NULL THEN false
            ELSE has_table_privilege(current_user, to_regclass('public.' || table_name), 'DELETE') END AS can_delete
FROM reading_tables
ORDER BY table_name;

-- A dedicated runtime login should have no inherited role memberships.
SELECT parent.rolname AS inherited_role
FROM pg_auth_members membership
JOIN pg_roles parent ON parent.oid = membership.roleid
JOIN pg_roles member ON member.oid = membership.member
WHERE member.rolname = current_user
ORDER BY parent.rolname;

-- Expected: role flags show LOGIN=true and all elevated flags=false;
-- connection limit=5; schema_usage=true/schema_create=false;
-- SELECT/INSERT/UPDATE=true; DELETE/TRUNCATE/REFERENCES/TRIGGER=false;
-- RLS and expected policy=true; no inherited roles; reading-table privileges=false.

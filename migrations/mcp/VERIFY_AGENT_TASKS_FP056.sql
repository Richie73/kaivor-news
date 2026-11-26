-- FP056 READ-ONLY PREFLIGHT. Run in the dedicated TEST project only.
-- This script does not create, alter, grant, revoke, or delete anything.

SELECT current_database() AS database_name, current_user AS executing_role,
       inet_server_addr() AS server_address, version() AS postgres_version;

SELECT to_regclass('public.agent_tasks') AS agent_tasks_table;

SELECT rolname, rolcanlogin, rolsuper, rolcreatedb, rolcreaterole
FROM pg_roles
WHERE rolname IN ('kaivor_mcp', 'kaivor_mcp_migrator', 'kaivor_mcp_test_cleanup')
ORDER BY rolname;

SELECT
  has_schema_privilege('kaivor_mcp', 'public', 'USAGE') AS runtime_schema_usage,
  has_table_privilege('kaivor_mcp', 'public.agent_tasks', 'SELECT') AS runtime_select,
  has_table_privilege('kaivor_mcp', 'public.agent_tasks', 'INSERT') AS runtime_insert,
  has_table_privilege('kaivor_mcp', 'public.agent_tasks', 'UPDATE') AS runtime_update,
  has_table_privilege('kaivor_mcp', 'public.agent_tasks', 'DELETE') AS runtime_delete;

-- Expected: table exists; runtime role has USAGE/SELECT/INSERT/UPDATE;
-- runtime_delete is false. This query reports facts; it does not enforce them.

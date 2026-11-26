-- Read-only FP054 database permission and schema verification.
-- Run using the same database role configured for the MCP service.
SELECT current_user AS connected_role,
       has_table_privilege(current_user, 'public.agent_tasks', 'SELECT') AS can_select,
       has_table_privilege(current_user, 'public.agent_tasks', 'INSERT') AS can_insert,
       has_table_privilege(current_user, 'public.agent_tasks', 'UPDATE') AS can_update,
       has_table_privilege(current_user, 'public.agent_tasks', 'DELETE') AS can_delete;

SELECT column_name, data_type, is_nullable
FROM information_schema.columns
WHERE table_schema = 'public' AND table_name = 'agent_tasks'
ORDER BY ordinal_position;

SELECT indexname, indexdef
FROM pg_indexes
WHERE schemaname = 'public' AND tablename = 'agent_tasks'
ORDER BY indexname;

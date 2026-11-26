-- Read-only verification. Run as the exact database role used by MCP.
SELECT current_user AS connected_role,
       to_regclass('public.agent_tasks') IS NOT NULL AS table_exists,
       has_schema_privilege(current_user, 'public', 'USAGE') AS schema_usage,
       has_table_privilege(current_user, 'public.agent_tasks', 'SELECT') AS can_select,
       has_table_privilege(current_user, 'public.agent_tasks', 'INSERT') AS can_insert,
       has_table_privilege(current_user, 'public.agent_tasks', 'UPDATE') AS can_update,
       has_table_privilege(current_user, 'public.agent_tasks', 'DELETE') AS can_delete;

SELECT column_name, data_type
FROM information_schema.columns
WHERE table_schema = 'public' AND table_name = 'agent_tasks'
ORDER BY ordinal_position;

SELECT indexname, indexdef
FROM pg_indexes
WHERE schemaname = 'public' AND tablename = 'agent_tasks'
ORDER BY indexname;

-- Expected runtime-role privileges: SELECT/INSERT/UPDATE true; DELETE false.
-- This script does not change schema or privileges.

-- Review inherited role memberships separately: inherited grants can widen
-- effective privileges even when direct table grants are least-privilege.
SELECT parent.rolname AS inherited_role
FROM pg_auth_members membership
JOIN pg_roles parent ON parent.oid = membership.roleid
JOIN pg_roles member ON member.oid = membership.member
WHERE member.rolname = current_user
ORDER BY parent.rolname;

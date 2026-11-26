-- FP058 read-only security verification. Run while connected as kaivor_mcp.
-- No schema or data is changed by this file.

SELECT current_database() AS database_name,
       current_user AS connected_role,
       current_user = 'kaivor_mcp' AS correct_runtime_role,
       current_setting('ssl') AS ssl_setting;

SELECT rolname, rolcanlogin, rolsuper, rolcreatedb, rolcreaterole,
       rolreplication, rolbypassrls, rolinherit, rolconnlimit
FROM pg_roles
WHERE rolname = current_user;

SELECT to_regclass('public.agent_tasks') IS NOT NULL AS task_table_exists,
       has_schema_privilege(current_user, 'public', 'USAGE') AS schema_usage,
       has_table_privilege(current_user, 'public.agent_tasks', 'SELECT') AS can_select,
       has_table_privilege(current_user, 'public.agent_tasks', 'INSERT') AS can_insert,
       has_table_privilege(current_user, 'public.agent_tasks', 'UPDATE') AS can_update,
       has_table_privilege(current_user, 'public.agent_tasks', 'DELETE') AS can_delete,
       has_table_privilege(current_user, 'public.agent_tasks', 'TRUNCATE') AS can_truncate,
       has_table_privilege(current_user, 'public.agent_tasks', 'REFERENCES') AS can_references,
       has_table_privilege(current_user, 'public.agent_tasks', 'TRIGGER') AS can_trigger;

-- Existing Reading tables must not be accessible to the MCP runtime role.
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

-- No inherited memberships should be present for the dedicated login.
SELECT parent.rolname AS inherited_role
FROM pg_auth_members membership
JOIN pg_roles parent ON parent.oid = membership.roleid
JOIN pg_roles member ON member.oid = membership.member
WHERE member.rolname = current_user
ORDER BY parent.rolname;

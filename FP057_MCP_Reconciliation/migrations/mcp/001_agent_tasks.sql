-- FP052: durable agent task storage for the standalone MCP service.
-- Apply explicitly in the existing Supabase project's SQL Editor.
CREATE TABLE IF NOT EXISTS public.agent_tasks (
    task_id text PRIMARY KEY,
    assigned_to text NOT NULL,
    task_type text NOT NULL,
    status text NOT NULL CHECK (status IN ('awaiting_approval','pending','running','completed','failed')),
    task_json jsonb NOT NULL,
    result_json jsonb,
    error_code text,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_agent_tasks_status_created
    ON public.agent_tasks (status, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_agent_tasks_created
    ON public.agent_tasks (created_at DESC);
-- No browser/API roles or PUBLIC receive access. The MCP service connects using
-- a dedicated private PostgreSQL login role, never an anon/authenticated key.
REVOKE ALL ON TABLE public.agent_tasks FROM PUBLIC;
REVOKE ALL ON TABLE public.agent_tasks FROM anon, authenticated;

-- After creating a dedicated login role in the database's role-management UI,
-- grant only the permissions required by the MCP runtime (no DELETE, TRUNCATE,
-- REFERENCES, TRIGGER, schema CREATE, or access to Reading tables):
-- GRANT USAGE ON SCHEMA public TO kaivor_mcp_runtime;
-- GRANT SELECT, INSERT, UPDATE ON TABLE public.agent_tasks TO kaivor_mcp_runtime;

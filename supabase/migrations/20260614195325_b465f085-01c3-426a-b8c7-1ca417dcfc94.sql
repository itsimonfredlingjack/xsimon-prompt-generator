
CREATE TABLE public.tool_audit_log (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id uuid NOT NULL,
  thread_id uuid NOT NULL REFERENCES public.chat_threads(id) ON DELETE CASCADE,
  message_id uuid,
  tool_name text NOT NULL,
  tool_call_id text NOT NULL,
  input jsonb,
  output jsonb,
  severity text NOT NULL CHECK (severity IN ('high','medium')),
  reason text NOT NULL,
  status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','approved','denied','completed','failed')),
  duration_ms integer,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
GRANT SELECT, INSERT, UPDATE, DELETE ON public.tool_audit_log TO authenticated;
GRANT ALL ON public.tool_audit_log TO service_role;
ALTER TABLE public.tool_audit_log ENABLE ROW LEVEL SECURITY;
CREATE POLICY "audit_select_own" ON public.tool_audit_log FOR SELECT TO authenticated USING (auth.uid() = user_id);
CREATE INDEX tool_audit_log_user_created_idx ON public.tool_audit_log (user_id, created_at DESC);
CREATE INDEX tool_audit_log_thread_idx ON public.tool_audit_log (thread_id);
CREATE INDEX tool_audit_log_call_idx ON public.tool_audit_log (tool_call_id);
CREATE TRIGGER tool_audit_log_updated BEFORE UPDATE ON public.tool_audit_log FOR EACH ROW EXECUTE FUNCTION public.update_updated_at_column();

CREATE TABLE public.tool_approvals (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id uuid NOT NULL,
  thread_id uuid NOT NULL REFERENCES public.chat_threads(id) ON DELETE CASCADE,
  tool_call_id text NOT NULL UNIQUE,
  tool_name text NOT NULL,
  decision text NOT NULL DEFAULT 'pending' CHECK (decision IN ('pending','approved','denied')),
  approve_forever boolean NOT NULL DEFAULT false,
  decided_at timestamptz,
  decided_by uuid,
  created_at timestamptz NOT NULL DEFAULT now()
);
GRANT SELECT, INSERT, UPDATE, DELETE ON public.tool_approvals TO authenticated;
GRANT ALL ON public.tool_approvals TO service_role;
ALTER TABLE public.tool_approvals ENABLE ROW LEVEL SECURITY;
CREATE POLICY "approvals_select_own" ON public.tool_approvals FOR SELECT TO authenticated USING (auth.uid() = user_id);
CREATE INDEX tool_approvals_user_idx ON public.tool_approvals (user_id);

CREATE TABLE public.danger_allowlist (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id uuid NOT NULL,
  tool_name text NOT NULL,
  command_signature text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (user_id, tool_name, command_signature)
);
GRANT SELECT, INSERT, DELETE ON public.danger_allowlist TO authenticated;
GRANT ALL ON public.danger_allowlist TO service_role;
ALTER TABLE public.danger_allowlist ENABLE ROW LEVEL SECURITY;
CREATE POLICY "allowlist_select_own" ON public.danger_allowlist FOR SELECT TO authenticated USING (auth.uid() = user_id);
CREATE POLICY "allowlist_delete_own" ON public.danger_allowlist FOR DELETE TO authenticated USING (auth.uid() = user_id);

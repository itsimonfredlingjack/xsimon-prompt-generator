-- storage_watchers
CREATE TABLE public.storage_watchers (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id UUID NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
  bucket TEXT NOT NULL,
  path_prefix TEXT NOT NULL DEFAULT '',
  event_types TEXT[] NOT NULL DEFAULT ARRAY['INSERT']::text[],
  instructions TEXT NOT NULL,
  enabled BOOLEAN NOT NULL DEFAULT true,
  last_triggered_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
GRANT SELECT, INSERT, UPDATE, DELETE ON public.storage_watchers TO authenticated;
GRANT ALL ON public.storage_watchers TO service_role;
ALTER TABLE public.storage_watchers ENABLE ROW LEVEL SECURITY;
CREATE POLICY "Users manage own watchers" ON public.storage_watchers
  FOR ALL USING (auth.uid() = user_id) WITH CHECK (auth.uid() = user_id);
CREATE TRIGGER storage_watchers_updated_at
BEFORE UPDATE ON public.storage_watchers
FOR EACH ROW EXECUTE FUNCTION public.update_updated_at_column();

-- custom_apis
CREATE TABLE public.custom_apis (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id UUID NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
  name TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  base_url TEXT NOT NULL,
  auth_header_name TEXT,
  auth_header_value TEXT,
  default_headers JSONB NOT NULL DEFAULT '{}'::jsonb,
  enabled BOOLEAN NOT NULL DEFAULT true,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (user_id, name)
);
GRANT SELECT, INSERT, UPDATE, DELETE ON public.custom_apis TO authenticated;
GRANT ALL ON public.custom_apis TO service_role;
ALTER TABLE public.custom_apis ENABLE ROW LEVEL SECURITY;
CREATE POLICY "Users manage own custom_apis" ON public.custom_apis
  FOR ALL USING (auth.uid() = user_id) WITH CHECK (auth.uid() = user_id);
CREATE TRIGGER custom_apis_updated_at
BEFORE UPDATE ON public.custom_apis
FOR EACH ROW EXECUTE FUNCTION public.update_updated_at_column();

-- Public view that hides the auth header value
CREATE VIEW public.custom_apis_public
WITH (security_invoker = true)
AS
SELECT
  id, user_id, name, description, base_url, auth_header_name,
  default_headers, enabled, created_at, updated_at,
  (auth_header_value IS NOT NULL AND length(auth_header_value) > 0) AS has_auth
FROM public.custom_apis;
GRANT SELECT ON public.custom_apis_public TO authenticated;
GRANT ALL ON public.custom_apis_public TO service_role;

-- Read-only SELECT executor for the agent. Uses SECURITY INVOKER
-- so RLS on whatever tables the user is querying still applies.
CREATE OR REPLACE FUNCTION public.run_user_select(query_text TEXT)
RETURNS JSONB
LANGUAGE plpgsql
SECURITY INVOKER
SET search_path = public
AS $$
DECLARE
  trimmed TEXT;
  result JSONB;
BEGIN
  trimmed := lower(btrim(query_text));
  IF trimmed !~ '^(select|with)\s' THEN
    RAISE EXCEPTION 'Only SELECT/WITH queries are allowed';
  END IF;
  IF trimmed ~ '\m(insert|update|delete|drop|alter|truncate|grant|revoke|create|comment)\M' THEN
    RAISE EXCEPTION 'Forbidden keyword detected';
  END IF;
  IF position(';' in btrim(trimmed, ';')) > 0 THEN
    RAISE EXCEPTION 'Multiple statements are not allowed';
  END IF;

  EXECUTE format('SELECT coalesce(jsonb_agg(t), ''[]''::jsonb) FROM (%s LIMIT 100) t', query_text)
    INTO result;
  RETURN result;
END;
$$;
GRANT EXECUTE ON FUNCTION public.run_user_select(TEXT) TO authenticated;
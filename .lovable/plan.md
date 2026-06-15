# Tool & Integration Expansion

Five new tool categories added to the chat agent, all gated through the existing danger/approval and audit pipeline. Connector-based where possible — no BYO credentials.

## 1. Browser / Web (Firecrawl)

Two new built-in tools registered in `supabase/functions/chat/index.ts`:
- `web_search({ query, limit })` — calls Firecrawl `/v2/search`.
- `browse_url({ url, format })` — calls Firecrawl `/v2/scrape` with `formats: ['markdown']` or `['summary']`.

Both require the **Firecrawl** connector. If `FIRECRAWL_API_KEY` is missing, tools return `{ error: "Firecrawl not connected" }` with a friendly hint. Connect via `standard_connectors--connect` (firecrawl) — agent prompts user once.

## 2. File System Watcher (Supabase Storage)

**New table** `storage_watchers`:
`id`, `user_id`, `bucket`, `path_prefix`, `event_types` (text[] — INSERT/UPDATE/DELETE), `instructions` (text — what the agent should do), `enabled`, `last_triggered_at`, `created_at`.

**New edge function** `storage-watch/index.ts`: webhook receiver. Configured as a Supabase Storage webhook for each watched bucket (auto-deployed). On invocation:
1. Match `bucket` + `path_prefix` against `storage_watchers`.
2. For each match, create a new `chat_thread` (or reuse a pinned "Watcher" thread) and insert a system-style user message: `[Watcher fired: ${event} on ${path}]\n${instructions}`.
3. Realtime subscription in Chat sidebar surfaces newly created watcher threads.

**Watchers page** `/watchers`: list, create, toggle, delete watchers. Picks bucket from existing storage buckets via dropdown.

## 3. Calendar & Email (Connectors)

Three new built-in tools, all gated via gateway:
- `calendar_list_events({ timeMin, timeMax, maxResults })` — Google Calendar gateway, `users/me/calendarList` + `events`.
- `email_list_messages({ query, limit })` — Gmail gateway, `users/me/messages?q=...`.
- `email_send_draft({ to, subject, body })` — Gmail gateway, creates a **draft** only (never auto-sends). Returns draft ID + link.

All three require their respective connectors. Tools return graceful error when not connected. Drafts (not direct send) keep the safety surface small.

## 4. Database / SQL Tool

One built-in tool `db_query({ sql })`:
- Validates SQL is SELECT-only (regex: must start with `select` after trim, no `;` mid-statement, reject `insert|update|delete|drop|alter|truncate|grant|create`).
- Executes against the user's own Lovable DB via a new **SECURITY INVOKER** RPC `public.run_user_select(query_text text)` that runs as `auth.uid()` so RLS applies.
- Returns first 100 rows as JSON.
- Anything other than SELECT → classified as `dangerous` by the existing danger gate → inline approval card.

## 5. API Builder

**New table** `custom_apis`:
`id`, `user_id`, `name`, `base_url`, `auth_header_name` (e.g. `Authorization`), `auth_header_value`, `default_headers` (jsonb), `description`, `enabled`, `created_at`.

`auth_header_value` is **server-only** — never returned to client (RLS allows `select` only of non-secret columns through a view `custom_apis_public`).

One built-in tool `call_custom_api({ apiName, method, path, body, query })`:
- Looks up `custom_apis` row by name (scoped to user).
- Composes URL `{base_url}{path}` with query.
- Injects `auth_header_name: auth_header_value`.
- Fetches, returns `{ status, headers, body }` (truncated body to 8KB).
- Every call goes through the danger gate → DELETE/PUT/PATCH require approval.

**APIs page** `/apis`: list, add, edit, delete custom APIs. Form: name, base URL, auth header name, auth header value (write-only input), description.

## Files

**New:**
- `supabase/functions/_shared/firecrawl.ts` — thin Firecrawl client.
- `supabase/functions/_shared/connector-gateway.ts` — helper for Gmail/Calendar gateway calls.
- `supabase/functions/storage-watch/index.ts` — webhook receiver.
- `supabase/migrations/<ts>_tool_expansion.sql` — `storage_watchers`, `custom_apis`, `run_user_select` function, RLS, GRANTs.
- `src/pages/Watchers.tsx`
- `src/pages/Apis.tsx`

**Edited:**
- `supabase/functions/chat/index.ts` — register 6 new tools (`web_search`, `browse_url`, `calendar_list_events`, `email_list_messages`, `email_send_draft`, `db_query`, `call_custom_api`); load enabled `custom_apis` to enumerate them in tool descriptions.
- `supabase/functions/_shared/danger.ts` — add SELECT-only validator for `db_query`; add destructive-HTTP detection for `call_custom_api`.
- `src/App.tsx` — add `/watchers` and `/apis` routes.
- `src/pages/Chat.tsx` — sidebar links for Watchers and APIs.
- `src/components/command-palette/CommandPalette.tsx` — entries for Watchers / APIs.
- `src/components/chat/tool-icons.ts` — icons for new tools (Globe, Search, Calendar, Mail, Database, Webhook).

## Connectors prompted

After files are written, I'll prompt to connect:
1. **Firecrawl** (browser/search)
2. **Google Calendar**
3. **Gmail**

Each via `standard_connectors--connect`. User can skip any; corresponding tools just return "not connected" until they do.

## Out of scope

- Playwright/JS rendering for browse_url (Firecrawl handles JS).
- Two-way email send (only drafts).
- Webhook auto-registration to external buckets (only the project's own buckets).
- Per-user custom DB connection strings.
- OAuth-protected REST APIs (just static auth headers).
- Editing custom API headers from the agent itself.

## Acceptance checks

- `web_search` and `browse_url` work after Firecrawl is connected; return clear "not connected" error before.
- Uploading a file to a watched bucket creates a new chat thread with the watcher instructions.
- `calendar_list_events` returns the user's upcoming events after connecting Google Calendar.
- `email_send_draft` creates a Gmail draft (visible at https://mail.google.com/mail/u/0/#drafts).
- `db_query` with a SELECT works; with a DELETE shows the danger approval card.
- Adding a custom API on `/apis`, then asking the agent to call it, routes through `call_custom_api` correctly with the stored auth header.

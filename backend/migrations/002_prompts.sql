-- Prompt Builder: prompts, nondestructive versions, technique/terminology catalog
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS prompts (
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL,
  title TEXT NOT NULL DEFAULT 'Untitled prompt',
  status TEXT NOT NULL DEFAULT 'draft',
  current_version_id TEXT,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX IF NOT EXISTS idx_prompts_user_updated ON prompts(user_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS prompt_versions (
  id TEXT PRIMARY KEY,
  prompt_id TEXT NOT NULL REFERENCES prompts(id) ON DELETE CASCADE,
  user_id TEXT NOT NULL,
  version_number INTEGER NOT NULL,
  -- Raw notes preserved beside the built prompt (nondestructive history).
  raw_input TEXT NOT NULL DEFAULT '',
  built_prompt TEXT NOT NULL DEFAULT '',
  -- JSON: { role, context, instructions, examples, output_format }
  sections TEXT NOT NULL DEFAULT '{}',
  metadata TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
  UNIQUE (prompt_id, version_number)
);
CREATE INDEX IF NOT EXISTS idx_prompt_versions_prompt ON prompt_versions(prompt_id, version_number);

-- Catalog the creative pass (fas 4) draws terminology from.
CREATE TABLE IF NOT EXISTS prompt_techniques (
  id TEXT PRIMARY KEY,
  slug TEXT NOT NULL UNIQUE,
  domain TEXT NOT NULL,
  term TEXT NOT NULL,
  definition TEXT NOT NULL DEFAULT '',
  examples TEXT NOT NULL DEFAULT '[]',
  tags TEXT NOT NULL DEFAULT '[]',
  enabled INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX IF NOT EXISTS idx_prompt_techniques_domain ON prompt_techniques(domain, enabled);

-- Seed core code + visual-design terminology (single-user catalog).
INSERT OR IGNORE INTO prompt_techniques (id, slug, domain, term, definition, examples, tags) VALUES
  ('tech-code-idempotent', 'code-idempotent', 'code', 'idempotent',
   'An operation that can be repeated without changing the result beyond the first application.',
   '["Make the migration idempotent","Retry the webhook handler idempotently"]',
   '["api","reliability"]'),
  ('tech-code-race', 'code-race-condition', 'code', 'race condition',
   'A defect where correctness depends on uncontrolled timing between concurrent operations.',
   '["Avoid a race between token refresh and the in-flight request"]',
   '["concurrency"]'),
  ('tech-code-sse', 'code-sse', 'code', 'server-sent events',
   'Unidirectional server-to-client stream over HTTP for incremental updates.',
   '["Stream tokens as SSE","Abort the SSE reader on Stop"]',
   '["streaming"]'),
  ('tech-code-allowlist', 'code-allowlist', 'code', 'allowlist',
   'An explicit set of permitted values; anything else is rejected.',
   '["Allowlist ORDER BY columns","Unknown body keys return 400"]',
   '["security","sql"]'),
  ('tech-vd-hierarchy', 'vd-visual-hierarchy', 'visual_design', 'visual hierarchy',
   'Ordering of attention through size, weight, contrast, and spacing.',
   '["Establish hierarchy: brand, headline, one supporting line, CTA"]',
   '["layout","typography"]'),
  ('tech-vd-contrast', 'vd-contrast-ratio', 'visual_design', 'contrast ratio',
   'Luminance difference between text/UI and background (WCAG).',
   '["Keep body text above 4.5:1 contrast"]',
   '["a11y","color"]'),
  ('tech-vd-whitespace', 'vd-whitespace', 'visual_design', 'whitespace',
   'Intentional empty space that separates groups and reduces clutter.',
   '["Increase whitespace between sections; avoid card chrome in the hero"]',
   '["layout"]'),
  ('tech-vd-type-scale', 'vd-type-scale', 'visual_design', 'type scale',
   'A consistent set of font sizes with clear steps between levels.',
   '["Use a type scale where the brand outranks the headline"]',
   '["typography"]');

-- Tags on saved prompts (library search / filter).
PRAGMA foreign_keys = ON;

ALTER TABLE prompts ADD COLUMN tags TEXT NOT NULL DEFAULT '[]';

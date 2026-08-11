# Fas 3 — Datamodell och API

Läs `README.md` i den här katalogen först om du inte redan gjort det.

## Migration

`backend/migrations/002_prompts.sql`:

- prompter
- versioner — odestruktiva, med den råa inputen bevarad vid sidan av den byggda prompten
- en katalog över tekniker och terminologi som det kreativa passet i fas 4 hämtar ur

## Endpoints

Samma mönster som befintliga handlers:

- `/api/v1/prompts` — CRUD och versionshistorik, med allowlist för filter, sortering och
  body-nycklar precis som `backend/src/api/rest.ts` redan gör, så att okända fält ger 400.
- `/functions/v1/prompt-refine` — strömmande, med samma abortregistrering som
  chatthanteraren.

## Tester

Deno-tester i stil med `backend/tests/rest_contract_test.ts`, inklusive
allowlist-avvisningarna.

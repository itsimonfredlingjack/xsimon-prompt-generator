# Fas 0 — Identitet och isolering

Läs `README.md` i den här katalogen först om du inte redan gjort det.

Dubbletten och originalet `xsimon-agent` måste kunna leva sida vid sida på samma två
maskiner. Utan detta skriver de över varandras databas och konkurrerar om samma portar.
Den här fasen görs före allt annat, eftersom byte av config-sökvägar senare kolliderar med
den levande agenten.

## Namnbyte

Byt till `xsimon-prompt-generator` i desktopytan:

- `package.json`
- `src-tauri/Cargo.toml` (paketnamn och lib-namn)
- `productName` och `identifier` i `src-tauri/tauri.conf.json` — identifieraren måste skilja
  sig från `dev.xsimon.agent`
- `index.html`
- `src-tauri/capabilities/default.json` (beskrivningen)
- `README.md` och `docs/`

`cli/` lämnas orörd. Merparten av träffarna på "xsimon" i repot ligger där och är korrekta.

## Isolering av körtidsresurser

- `backend/src/paths.ts` — databaskatalogen ska bli `xsimon-prompt-generator`, inte delas
  med `xsimon-agent`. Kontrollera även `XSIMON_*`-miljövariablernas namn i samma fil.
- Device-credential: bestäm om den ska delas med agenten eller vara egen, och motivera
  valet. Om egen, uppdatera sökvägen på båda sidor och tala om exakt vad jag behöver kopiera
  manuellt till Ubuntu-maskinen.
- Backend-porten 54321 och Vite-porten 8080 används av originalet. Välj nya, och följ
  ändringen hela vägen genom CSP:n i `tauri.conf.json`, CORS-allowlisten i
  `backend/src/cors.ts`, `.env.example`, `scripts/`-filerna och tunnelkommandot i
  dokumentationen.
- `.git/config` pekar på `itsimonfredlingjack/xsimon-agent`. Ta bort remoten eller peka om
  den — annars går en oavsiktlig push till fel repo.

## Modellnamnen

Byt samtidigt de historiska namnen till något som beskriver verkligheten:
`LLAMA_SERVER_BASE_URL`, `LLAMA_SERVER_MODEL`, `createLlamaCppProvider`. Gäller
backend-koden, `.env.example`, tester och dokumentation. Värdena är redan korrekta — det är
bara namnen som ska ändras i den här fasen.

## Klart när

`rg -i xsimon` utanför `cli/` returnerar bara avsiktliga träffar, och båda projekten kan
köras samtidigt utan att röra varandras data.

# Fas 2 — Modellagret

Läs `README.md` i den här katalogen först om du inte redan gjort det.

Ersätt LM Studio-adaptern i `backend/src/lib/ai-gateway.ts` med ett llama.cpp-lager som gör
tre saker den nuvarande inte gör.

## Upptäcker modell-id själv

Modell-id är en absolut sökväg till GGUF-filen och ändras när modellen byts. Hämta det från
`GET /v1/models` vid uppstart i stället för att kräva att jag håller `.env` synkroniserad.

## Håller kontextbudget

Läs `n_ctx` från `/v1/models` (`data[0].meta.n_ctx`, nu **16384** efter omstart utan
`--mmproj`; tidigare 8192 med BF16-vision-encoder) och exponera en tokenbudget
som pipelinen kan fråga. Varje pass i fas 4 behöver veta hur mycket det får ta. Räkna tokens
approximativt om exakt räkning kräver beroenden som inte redan finns i projektet.

Om `n_ctx` går att höja ytterligare inom kvarvarande VRAM (~4,5 GB marginal vid 16384 /
~7746 MiB bruk) — säg vad du kommer fram till och vilka
startflaggor som skulle krävas, men ändra ingenting på servern utan att fråga. 32768 är
inte aktuellt i den här planen.

## Anropar med strikt schema

`response_format: {type: "json_schema", json_schema: {strict: true, ...}}` fungerar på build
b9976 och är verifierat mot den körande servern. Bygg en hjälpfunktion som tar ett
zod-schema, härleder JSON-schemat, anropar servern och returnerar typad data. Ett omförsök
vid valideringsfel, sedan ett tydligt fel uppåt.

Detta är grunden för hela fas 4 — pipelinen ska luta sig mot garanterad struktur i stället
för parsning av fritext.

## Behåll

Strömningen och abortregistret som `handleChat` och `/api/v1/chat/cancel` redan använder.

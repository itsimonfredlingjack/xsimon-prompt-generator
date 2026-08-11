# Prompt Builder — brief och fasplan

Läs den här filen först. Den innehåller mål, verifierat utgångsläge och arbetssätt.
Varje fas ligger i en egen fil i den här katalogen och läses när fasen börjar — inte innan.

- `fas-0-identitet.md` — app-identitet och isolering från den levande agenten
- `fas-1-fedora.md` — bygge och paketering på Fedora
- `fas-2-modellager.md` — llama.cpp-adapter, modell-id, kontextbudget, strikt schema
- `fas-3-data-api.md` — migration, prompt-endpoints, tester
- `fas-4-pipeline.md` — de tre passen (intent, komposition, kreativ berikning)
- `fas-5-ui.md` — gränssnittet
- `fas-6-bibliotek.md` — bibliotek, export, README

## Vad som byggs och varför

En desktopapplikation som tar rå, oredigerad text — anteckningar, transkriberat tal,
halvfärdiga idéer — och gör den till en genomarbetad prompt. Tre saker ska den kunna:

1. Strukturera om innehållet till roll, kontext, instruktioner, exempel och outputformat.
2. Föreslå fackterminologi som saknas, med tyngdpunkt på kod och visuell design, eftersom
   det oftast är ordvalet snarare än strukturen som avgör om en prompt ger ett skarpt
   resultat.
3. Låta mig redigera och versionera resultatet sektion för sektion.

Det kreativa passet ska alltid presenteras som förslag jag godkänner ett i taget, aldrig
som en tyst omskrivning. Jag behöver kunna se exakt vad modellen la till innan jag litar
på prompten.

## Utgångsläge — verifierat mot körande system

Repot är en dubblett av `xsimon-agent` (branch `desktop/remove-supabase`), en fungerande
Fedora-Tauri-app mot en Deno-backend på Ubuntu. Följande är kontrollerat, inte antaget:

**Modellservern.** llama.cpp `llama-server`, build `b9976`, på `http://127.0.0.1:8000/v1`
på Ubuntu-maskinen. Modellen är `unsloth/gemma-4-12b-it-GGUF`, kvantisering `UD-Q4_K_XL`,
11,9B parametrar, 7,35 GB vikter. Efter omstart till `-c 16384` utan `--mmproj` ligger
VRAM-bruket på ~7,75 GB av 12 GB (~4,5 GB marginal) — lägre än tidigare ~8,0 GB vid 8192
med BF16-mmproj. Modell-id i API-anrop är hela sökvägen till GGUF-filen (upptäcks via
`GET /v1/models`). Strikt `response_format: {type: "json_schema"}` fungerar och
validerar. Genomströmning ~164 tok/s prompt, ~42 tok/s generering.

**Kontextfönstret är 16384 tokens** (höjt från 8192; modellens träningsfönster är 262144).
Det är fortfarande en aktiv budget du fördelar per pass — inte något du hoppas räcker —
men tre separata pass förblir rätt arkitektur även med mer luft.

**Det som är historiskt i koden.** LM Studio används inte längre och Ollama används inte
alls. `LM_STUDIO_BASE_URL`, `LM_STUDIO_MODEL`, `createLmStudioProvider` och
`name: "lm-studio"` i `backend/src/lib/ai-gateway.ts` är kvarlevor från en tidigare
uppsättning. Värdena pekar redan rätt — det är namnen som ljuger om vad som körs.

**Säkerhetsmodellen behålls oförändrad.** En långlivad device-credential i
`~/.config/<app>/device-token` (mode 600) läses enbart av Rust, växlas mot korta
sessionstokens via `POST /api/v1/session`, och webview ser aldrig originalet. Vid 401
remintar skalet en gång och gör om anropet.

**`cli/` är en separat produktyta och ska inte röras** — varken kod, namn eller beroenden.
Den innehåller merparten av träffarna på "xsimon" i repot och de träffarna är korrekta där.

**Om du inte når Ubuntu-servern från sessionen:** säg det, och arbeta mot siffrorna ovan
som specifikation i stället. Ingen fas kräver att servern startas om.

## Arbetssätt

Arbeta en fas i taget och stanna för avstämning efter varje. Håll dig inom `src/`,
`src-tauri/`, `backend/`, `scripts/` och `docs/`.

Läs filer innan du uttalar dig om dem. Repot innehåller kod från flera generationer av
projektet och gissningar om vad en fil gör kommer att vara fel.

Väg reversibilitet innan du agerar. Redigera filer, kör tester och bygg utan att fråga.
Fråga innan något svårreverserat: att radera filer, skriva över `~/.config`- eller
`~/.local/share`-innehåll som det befintliga `xsimon-agent` också använder,
`git push --force`, eller att stoppa och starta om llama-server på Ubuntu. Om du kör fast,
leta inte efter en destruktiv genväg — beskriv hindret i stället.

Gör rutinmässiga bedömningar själv och stäm av bara när olika tolkningar skulle leda till
materiellt olika arbete. Om något i uppgiften verkar felaktigt eller om det finns ett bättre
angreppssätt: säg det i en mening och fortsätt som beskrivet, i stället för att tyst byta
riktning.

Bygg det som efterfrågas. Detta är en enanvändarapp på två maskiner jag äger — lägg inte
till felhantering för scenarier som inte kan inträffa, abstraktioner för hypotetiska
framtida behov, eller konfigurerbarhet jag inte bett om.

Säg i en mening vad du ska göra innan första verktygsanropet. Under arbetet: uppdatering
bara när du hittar något viktigt eller byter riktning. När fasen är klar: börja med
utfallet, detaljerna efteråt. Delegera till subagent bara för breda undersökningar över
många filer, inte för arbete du gör själv på en handfull anrop.

> **Exempel på bra fasrapport:**
> "Fas 1 klar — `tauri build` ger nu en installerbar rpm. Bytte targets från msi/nsis till
> deb/rpm/appimage, lade till `scripts/fedora-setup.sh` för byggberoenden, och satte
> `WEBKIT_DISABLE_DMABUF_RENDERER=1` i dev-skriptet eftersom fönstret annars ritas tomt på
> Wayland med NVIDIA. En sak att känna till: `panic = "abort"` i release-profilen gör att
> `cargo test --release` inte går att köra — löste det med en separat testprofil."

**Effort:** `high` genom fas 0–1 och 5–6, `xhigh` för fas 2–4 där kontextbudgeten och den
strikta schemastyrningen är den svåra delen.

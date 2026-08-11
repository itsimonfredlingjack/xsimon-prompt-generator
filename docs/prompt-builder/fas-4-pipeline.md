# Fas 4 — Pipelinen

Läs `README.md` i den här katalogen först om du inte redan gjort det.

Tre separata pass, inte ett stort anrop. Skälet är att jag ska kunna köra om ett pass utan
att bygga om resten, och att kontextbudgeten (nu 16k, tidigare 8k) fortfarande ska fördelas
medvetet per pass — inte dumpas i ett enda anrop.

## Pass A — intentextraktion

Rå input in, strikt JSON ut: uppgiftens kärna, målmodell, önskat format, hårda krav, och
vilka fält som saknas för att prompten ska bli bra. Temperatur 0. Använd schemahjälparen
från fas 2.

## Pass B — komposition

Bygg den färdiga prompten deterministiskt i TypeScript från JSON:en, med modellen som
formulerare per sektion. Samma input ska ge samma struktur, och varje sektion ska kunna
byggas om isolerat utan att resten skrivs över — det är vad som gör sektionsredigeringen i
fas 5 möjlig.

## Pass C — kreativ berikning

Körs på begäran mot en färdig prompt. Returnerar strukturerade förslag — starkare
terminologi, saknade begrepp, stilreferenser för kod och för visuell design — var och en med
motivering, som en lista jag accepterar eller avvisar en i taget. Aldrig en tyst omskrivning.

## Kontextbudget

Håll systemprompten per pass kort och skicka bara den delmängd av föregående pass som nästa
faktiskt behöver. Fråga budgeten från modellagret i stället för att hårdkoda siffror.

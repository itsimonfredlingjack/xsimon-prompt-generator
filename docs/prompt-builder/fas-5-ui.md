# Fas 5 — Gränssnitt

Läs `README.md` i den här katalogen först om du inte redan gjort det.

Tre ytor, byggda på befintliga shadcn-komponenter och den kommandopalett som redan finns:

- **Vänster:** rå input. Stort, ostört fält. `src/hooks/use-voice-input.ts` finns — koppla in
  det, eftersom en del av materialet kommer som transkriberat tal.
- **Mitten:** prompten som redigerbara sektionsblock, där varje block kan byggas om
  individuellt och låsas mot omskrivning.
- **Höger:** förslagen från pass C med acceptera/avvisa per förslag, samt versionshistorik.

Modellkopplingens status ska synas i gränssnittet via `/api/v1/status` — jag ska se direkt
att servern inte svarar i stället för att undra varför inget händer. Visa också hur mycket
av kontextbudgeten den aktuella prompten tar, av samma skäl.

Behåll strömmande utskrift och en stoppknapp som faktiskt avbryter generering uppströms.

## Utseende

Det här är ett verktyg jag använder dagligen i långa pass, så gå på en bestämd, mörk och
lågkontrasterande estetik med tydlig typografisk hierarki mellan råtext, byggd prompt och
förslag. Undvik den generiska defaulten med Inter på vitt och lila gradienter — välj
typsnitt, färgskala och rytm medvetet och motivera valen kort.

## Gammal yta

De gamla sidorna från den tidigare produktidén (Dashboard, Bugs, Watchers, Analytics, Apis,
Memory) får döljas från navigationen. Skriv inte om dem.

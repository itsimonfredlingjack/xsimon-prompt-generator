# xsimon — komplett setup-guide (dual boot Windows + openSUSE)

Den här guiden täcker allt vi satt upp: GitHub-repos, vad som är kod vs skräp, hur dual boot fungerar, och exakt hur du kör stacken på openSUSE.

---

## 1. Översikt — vad du har

Du kör **samma fysiska dator** med dual boot:

| OS | Roll |
|----|------|
| **Windows** | Där du utvecklat hittills |
| **openSUSE** | Där du ska köra framöver |

Det är **inte** en annan maskin. Samma GPU, samma disk — bara två operativsystem.

### Två riktiga projekt (kod)

| Projekt | Vad det gör | Var det låg på Windows |
|---------|-------------|------------------------|
| **xsimon-agent** | Desktop-app (Tauri) + webb-UI + Supabase edge functions | `C:\Projects\xsimon-agent-app\xsimon-agent\` |
| **gemma-toolbelt** | MCP-server med ~36 AI-verktyg (Python) | `C:\Users\Simon\.lmstudio\gemma-toolbelt\` |

### GitHub-repos (privata)

| Repo | URL | Branch |
|------|-----|--------|
| xsimon-agent | https://github.com/itsimonfredlingjack/xsimon-agent | `master` |
| gemma-toolbelt | https://github.com/itsimonfredlingjack/gemma-toolbelt | `main` |

GitHub är **backup och synk** — så du kan hämta koden på Linux och hålla Windows/Linux i fas om du bootar båda.

### INTE kod — ska inte till GitHub

| Mapp/fil | Vad det är | Gör så här |
|----------|------------|------------|
| `C:\Projects\xsimon-agent-app\mcps\` | Grok/Cursor-cache (GitHub/Linear MCP-verktyg) | Radera (regenereras av editorn) |
| `C:\Projects\xsimon-agent-app\terminals\` | Terminal-sessioner från editorn | Radera |
| `C:\Projects\xsimon-agent-app\XSIMON AGENT.zip` | Gammal backup | Radera |
| `C:\Projects\AIplayground\` | Gammalt projekt | Radera |
| `C:\Projects\rag\` | Gammalt projekt | Radera |
| `C:\Projects\agentic-devops-pipeline-v2\` | Gammalt projekt | Radera |

### Secrets — aldrig i git

Dessa filer finns **bara lokalt** på din dator:

```
xsimon-agent/.env
xsimon-agent/supabase/functions/.env.local
```

De är i `.gitignore`. Du måste **kopiera dem manuellt** från Windows till Linux (se steg 4).

---

## 2. Hur stacken hänger ihop

```
┌─────────────────────────────────────────────────────────┐
│                    openSUSE (samma PC)                   │
├─────────────────────────────────────────────────────────┤
│  LM Studio (:1234)     →  Gemma 4 12B modell            │
│  gemma-toolbelt (:8000)→  36 MCP-verktyg               │
│  xsimon-agent           →  React UI + Tauri desktop       │
│  edge functions (:54321)→ chat, memory, MCP-anrop       │
└─────────────────────────────────────────────────────────┘
         ↑                              ↑
         └──────── Supabase (moln) ─────┘  auth + databas
```

**Flöde:** Du skriver i appen → edge function `chat` → anropar LM Studio + Gemma Toolbelt → svar tillbaka.

---

## 3. openSUSE — steg för steg

### Steg 1: Grundpaket

```bash
sudo zypper refresh
sudo zypper install -y git curl wget gcc gcc-c++ make pkg-config \
  webkit2gtk3-devel libopenssl-devel gtk3-devel \
  libappindicator-gtk3-devel librsvg-devel python3 python3-pip
```

### Steg 2: Node.js (via nvm)

```bash
curl -o- https://raw.githubusercontent.com/nvm-sh/nvm/v0.40.3/install.sh | bash
source ~/.bashrc
nvm install 22
nvm use 22
node -v   # ska visa v22.x
```

### Steg 3: Rust (för Tauri desktop)

```bash
curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- -y
source ~/.cargo/env
rustc --version
```

### Steg 4: Deno (för edge functions)

```bash
curl -fsSL https://deno.land/install.sh | sh
echo 'export DENO_INSTALL="$HOME/.deno"' >> ~/.bashrc
echo 'export PATH="$DENO_INSTALL/bin:$PATH"' >> ~/.bashrc
source ~/.bashrc
deno --version
```

### Steg 5: Klona repos

```bash
mkdir -p ~/projects
cd ~/projects

git clone https://github.com/itsimonfredlingjack/xsimon-agent.git
git clone https://github.com/itsimonfredlingjack/gemma-toolbelt.git
```

### Steg 6: Kopiera secrets från Windows-partitionen

På dual boot kan Linux läsa din Windows-disk. Hitta den först:

```bash
# Kolla var Windows är monterad (namnet varierar)
ls /run/media/$USER/
# eller
ls /mnt/
```

Exempel om Windows heter `Windows` och användaren `Simon`:

```bash
WIN="/run/media/simon/Windows"

# Skapa env-filer från mall om Windows-filerna inte finns
cd ~/projects/xsimon-agent
cp .env.example .env
cp supabase/functions/.env.example supabase/functions/.env.local

# Kopiera från Windows (om de finns där)
cp "$WIN/Users/Simon/Projects/xsimon-agent-app/xsimon-agent/.env" .env 2>/dev/null || true
cp "$WIN/Users/Simon/Projects/xsimon-agent-app/xsimon-agent/supabase/functions/.env.local" \
   supabase/functions/.env.local 2>/dev/null || true
```

**Redigera sedan** om sökvägar skiljer sig:

```bash
nano .env
nano supabase/functions/.env.local
```

Viktiga variabler i `supabase/functions/.env.local`:

```env
SUPABASE_URL=https://eatfdtqdijcercexmtyw.supabase.co
SUPABASE_ANON_KEY=<din anon key>
SUPABASE_SERVICE_ROLE_KEY=<din service role key>
LM_STUDIO_BASE_URL=http://localhost:1234/v1
LM_STUDIO_MODEL=google/gemma-4-12b-qat
MCP_TOOLBELT_URL=<se avsnitt 5 nedan>
MCP_TOOLBELT_PROFILE=admin
MCP_TOOLBELT_TOKEN=<om du har token>
```

### Steg 7: Installera xsimon-agent

```bash
cd ~/projects/xsimon-agent
npm install
```

### Steg 8: Installera gemma-toolbelt

```bash
cd ~/projects/gemma-toolbelt
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
# Valfritt för PDF-verktyg:
# pip install pymupdf
```

Sätt miljövariabler (lägg i `~/.bashrc` eller kör manuellt):

```bash
export GEMMA_API_BASE="http://localhost:1234/v1"
export GEMMA_MODEL="google/gemma-4-12b-qat"
export GEMMA_PROJECT_ROOT="$HOME/projects"
export GEMMA_ALLOWED_ROOTS="$HOME"
export GEMMA_VAULT_PATH="$HOME/Obsidian"   # justera till din vault
```

### Steg 9: Installera LM Studio (Linux)

1. Ladda ner LM Studio för Linux från https://lmstudio.ai
2. Installera och starta
3. Ladda modellen **Gemma 4 12B** (samma som på Windows)
4. Gå till **Developer → Server** → starta server på port **1234**
5. Aktivera **tool use**

Modellfiler kan ligga på en delad NTFS-partition om du vill slippa ladda ner två gånger.

---

## 4. Starta allt (varje gång du ska jobba)

Öppna **3 terminaler**:

### Terminal 1 — LM Studio
Starta LM Studio (GUI), ladda Gemma, starta server på `:1234`.

### Terminal 2 — Gemma Toolbelt

```bash
cd ~/projects/gemma-toolbelt
source .venv/bin/activate
python server.py --http 8000
```

Körs på `http://127.0.0.1:8000`.

### Terminal 3 — xsimon-agent

**Webb-läge (enklast att testa):**

```bash
cd ~/projects/xsimon-agent
npm run dev:stack
```

Det startar edge functions + Vite. Öppna webbläsaren på den URL som visas (ofta `http://localhost:8080`).

**Desktop-läge (Tauri):**

```bash
cd ~/projects/xsimon-agent
npm run tauri:dev
```

### Kontrollera att functions kör

```bash
cd ~/projects/xsimon-agent
npm run functions:status
```

---

## 5. MCP Toolbelt + HTTPS (viktigt)

xsimon-agent edge functions kräver idag **`https://`** för MCP-URL:er. Lokal toolbelt kör **`http://127.0.0.1:8000`**.

**Alternativ:**

| Alternativ | Beskrivning |
|------------|-------------|
| **A. LM Studio stdio** | Kör toolbelt via LM Studios `mcp.json` (stdio) — funkar för LM Studio direkt, inte via xsimon-agent appen |
| **B. Lokal dev-fix** | Tillåt `http://127.0.0.1` i `supabase/functions/_shared/mcp.ts` (kan fixas i repo) |
| **C. HTTPS-proxy** | t.ex. Caddy med self-signed cert lokalt |

Tills B är fixat: toolbelt via LM Studio stdio funkar; integration via xsimon-agent appen kan kräva HTTPS-URL.

Exempel `mcp.json` för LM Studio (Linux-sökvägar):

```json
{
  "mcpServers": {
    "gemma-toolbelt": {
      "command": "python",
      "args": ["/home/simon/projects/gemma-toolbelt/server.py"],
      "env": {
        "GEMMA_API_BASE": "http://localhost:1234/v1",
        "GEMMA_MODEL": "google/gemma-4-12b-qat",
        "GEMMA_PROJECT_ROOT": "/home/simon/projects",
        "GEMMA_ALLOWED_ROOTS": "/home/simon",
        "GEMMA_VAULT_PATH": "/home/simon/Obsidian"
      }
    }
  }
}
```

---

## 6. npm-kommandon (referens)

| Kommando | Vad det gör |
|----------|-------------|
| `npm run dev` | Bara Vite (webb-UI) |
| `npm run dev:stack` | Edge functions + Vite |
| `npm run tauri:dev` | Desktop-app |
| `npm run tauri:build` | Bygg installer |
| `npm run functions:serve` | Bara edge functions |
| `npm run functions:status` | Kolla om functions kör |
| `npm run functions:stop` | Stoppa functions |
| `npm run lm:server` | Starta LM Studio server via CLI |

---

## 7. Städa Windows (när Linux fungerar)

Skriptet ligger i repot: `scripts/cleanup-windows.ps1`

Kopiera det till Windows eller kör från klonad mapp.

```powershell
# Torrkörning — visar vad som tas bort
pwsh -File scripts\cleanup-windows.ps1 -WhatIf

# Kör på riktigt (frågar om JA)
pwsh -File scripts\cleanup-windows.ps1

# Utan fråga
pwsh -File scripts\cleanup-windows.ps1 -Force
```

**Raderar:**
- `C:\Projects\AIplayground`
- `C:\Projects\rag`
- `C:\Projects\agentic-devops-pipeline-v2`
- `C:\Projects\xsimon-agent-app\mcps`
- `C:\Projects\xsimon-agent-app\terminals`
- `C:\Projects\xsimon-agent-app\XSIMON AGENT.zip`

**Behåller** (säkerhetskopia tills du är trygg):
- `C:\Projects\xsimon-agent-app\xsimon-agent\`
- `C:\Users\Simon\.lmstudio\gemma-toolbelt\`

Kör **inte** städning förrän du verifierat att Linux fungerar.

---

## 8. Snabb setup med skript (openSUSE)

```bash
cd ~/projects/xsimon-agent
bash scripts/setup-opensuse.sh
```

Skriptet installerar inte sudo-paket automatiskt — det visar vad som behövs och klonar/konfigurerar det det kan.

---

## 9. Felsökning

| Problem | Lösning |
|---------|---------|
| `npm install` failar | `nvm use 22`, kör igen |
| Tauri bygger inte | `sudo zypper install webkit2gtk3-devel gtk3-devel` |
| LM Studio svarar inte | Kolla att server kör på `:1234`, modell laddad |
| Functions startar inte | `deno --version`, kolla `supabase/functions/.env.local` |
| MCP tools saknas | Toolbelt igång? Kolla `MCP_TOOLBELT_URL` och HTTPS-kravet |
| Kan inte hitta Windows-disk | `ls /run/media/$USER/` efter boot |
| Auth funkar inte | Samma Supabase-nycklar i `.env` som på Windows? |

---

## 10. Checklista — du är klar när

- [ ] Båda repos klonade i `~/projects`
- [ ] `.env` och `.env.local` kopierade och ifyllda
- [ ] `npm install` OK i xsimon-agent
- [ ] `pip install -r requirements.txt` OK i gemma-toolbelt
- [ ] LM Studio kör med Gemma 12B på :1234
- [ ] `npm run dev:stack` eller `npm run tauri:dev` startar utan fel
- [ ] Du kan logga in och chatta i appen
- [ ] (Valfritt) Windows städat med cleanup-skriptet

---

## 11. Sammanfattning i en mening

**Dual boot = samma PC. Boota openSUSE → klona två repos från GitHub → kopiera `.env` från Windows-disken → installera Node/Rust/Deno/LM Studio → starta toolbelt + app → klart.**
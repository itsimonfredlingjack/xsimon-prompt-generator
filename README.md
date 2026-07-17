# xsimon

A local AI workspace for understanding, editing, and validating software—available as a desktop app and a keyboard-first terminal experience.

| **Desktop app** | **CLI** |
|:---|:---|
| A visual workspace for interacting with xsimon. | A focused terminal agent powered by your local llama.cpp model. |

## What you can do

Whether you use the desktop app or the CLI, xsimon provides a local-first environment to:
- Ask questions about a project and inspect files.
- Prepare focused edits to your codebase.
- Preview and approve changes before they are applied.
- Run controlled validation commands safely.
- Cancel work gracefully.
- Save and resume sessions without losing context.

## Quick Start

### Desktop application

Requires Node.js & npm.

```bash
npm install
npm run dev
```

### CLI

Requires Python 3.12+ and a local `llama.cpp` server.

```bash
cd cli
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e .
xsimon --health
xsimon
```

See the [CLI README](cli/README.md) for complete installation, configuration, and usage instructions.

## Safety and Local-First Design

xsimon is built with local-first security in mind. The CLI does not make arbitrary edits silently. Instead:
- Proposed edits and commands are always shown for your approval.
- Commands use structured arguments rather than an unrestricted shell.
- Optional Docker sandboxing can isolate approved project commands when available.
- You remain in control of your codebase at all times.

For detailed guarantees and limitations, read our security documentation:
- [Security Model](cli/SECURITY.md)
- [Threat Model](cli/THREAT_MODEL.md)

## Project Structure

```text
src/         Desktop application frontend
src-tauri/   Native desktop shell (Tauri)
cli/         Local agentic CLI (Python)
supabase/    Backend integration
```

## Technical Stack

The xsimon repository consists of two main surfaces built with modern, performant technologies:

- **Desktop App**: React, TypeScript, Vite, Tailwind CSS, and Tauri.
- **CLI**: Python and llama.cpp.

## Documentation

- [CLI README](cli/README.md)
- [Security](cli/SECURITY.md)
- [Threat Model](cli/THREAT_MODEL.md)
- [Changelog](cli/CHANGELOG.md)
- [Release Checklist](cli/RELEASE_CHECKLIST.md)

## License

MIT.

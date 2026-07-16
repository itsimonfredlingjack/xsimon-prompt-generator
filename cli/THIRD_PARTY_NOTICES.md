# Third-party notices

This package depends on open-source libraries. Licenses apply as distributed by
those projects. Approximate notices:

## httpx

- License: BSD-3-Clause
- https://github.com/encode/httpx

## prompt_toolkit

- License: BSD-3-Clause
- https://github.com/prompt-toolkit/python-prompt-toolkit

## platformdirs

- License: MIT
- https://github.com/platformdirs/platformdirs

## hatchling (build)

- License: MIT
- https://github.com/pypa/hatch

## pytest / pytest-httpserver / ruff (dev)

- pytest: MIT
- pytest-httpserver: MIT
- ruff: MIT

## CoreCoder reference material

Command timeout / process-group ideas were informed by CoreCoder reference
sources under MIT where applicable. Runtime code does **not** depend on
CoreCoder and does not use `shell=True`.

## llama.cpp

The CLI talks to a local OpenAI-compatible HTTP server (typically llama.cpp).
llama.cpp is a separate project and is not redistributed in this package.

---

Full license texts for dependencies are available from their upstream
repositories and from installed package metadata (`pip show <name>`).

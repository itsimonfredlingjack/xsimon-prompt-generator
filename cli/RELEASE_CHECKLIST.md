# Release checklist (Phase 7)

## Status vocabulary

| Status | Meaning |
|--------|---------|
| `IMPLEMENTATION_COMPLETE` | Code, docs, packaging, and deterministic evals are in place |
| `RELEASE_QUALIFIED` | **All** mandatory gates have passing **evidence** |
| `RELEASE_NOT_QUALIFIED` | Implementation may be complete but evidence is missing or failing |
| `EVALUATION_NOT_RUN` | Suite not executed |
| `EVALUATION_INCONCLUSIVE` | Environment present but scoring incomplete |

Implementation complete ≠ release qualified.

## Mandatory gates

1. **Deterministic** — `python evals/runner.py --suite deterministic` → all cases PASS
2. **Live** — `python evals/runner.py --suite live --runs 5` → reliability thresholds
3. **Terminal / PTY** — `python evals/runner.py --suite terminal` → acceptance PASS
4. **Packaging** — wheel builds; clean venv install; `xsimon --version` / `--help` / `--health`

Any gate `NOT_RUN` or FAIL → `RELEASE_NOT_QUALIFIED`.

## Commands

```bash
cd cli
python3.12 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
pytest -q
ruff check .
python -m compileall src
python evals/runner.py --suite deterministic
python evals/runner.py --suite live --runs 5
python evals/runner.py --suite terminal
python -m build
# install wheel into a fresh venv and smoke-test entry point
```

## Forbidden

* Publishing without gate evidence
* Fabricating live/PTY PASS
* Adding `--yes` / production confirmation bypass
* Changing tool schemas or registry

## After qualification

* Tag only with human approval (not automated by this package)
* Do not auto-start Docker or stop Whisper

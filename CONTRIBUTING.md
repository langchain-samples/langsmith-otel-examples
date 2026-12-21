# Contributing

Run what CI runs before you push. From the repo root:

```bash
uv sync
uv run ruff check . && uv run ruff format --check .   # lint (syntax, unused names, imports) and format
shellcheck $(git ls-files '*.sh')
uv run python -m harness.check                        # fixtures vs expected.json, offline
uv run pytest                                         # harness, every vendor, repo limits
bash harness/collector_check.sh                       # through the real collector (Docker)
(cd collector/processors/elevenlabs && gofmt -l . && go vet ./... && go test ./...)
(cd collector/receivers/elevenlabs && gofmt -l . && go vet ./... && go test ./...)
```

Each vendor with its own `pyproject.toml` also runs `uv run pytest` in its folder.

## Limits

- Code files (`.py`, `.go`, `.sh`) stay at or under 500 lines. `tests/test_repo.py` fails past that; split the file.
- Fixtures are synthetic or recorded from test accounts: no customer names, real transcripts or credentials.

To add a vendor, follow "Add a vendor" in the [README](README.md).

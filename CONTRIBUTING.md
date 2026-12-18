# Contributing to xeval

Use GitHub issues for bugs and feature proposals. Include the xeval version,
the command, and a minimal synthetic example. See [SECURITY.md](SECURITY.md)
for vulnerabilities.

## Development

Install Python 3.11 or newer, uv, and Node.js 22 for report frontend changes.

```sh
uv sync --frozen
make check
uv run --frozen pre-commit install
```

For frontend changes, run `make frontend` and run `npm test` in
`frontend/report`. Commit the generated report assets when frontend sources
change. See [the development guide](doc/development.md) and
[the Python coding standard](doc/python-coding-standard.md).

Keep contributions focused. Include the expected behavior and verification
commands with each pull request. Use the commit format in [AGENTS.md](AGENTS.md).

Keep public examples synthetic and self-contained. Store private evaluation
cases under `.local/examples/`. Use mock services in tests so contributors can
run checks without provider accounts.

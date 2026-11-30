# Playbook: writing and debugging code

## Debugging method
1. Reproduce the failure with the smallest command. Read the full traceback.
2. Form one hypothesis at a time; confirm it before changing code.
3. Make the minimal fix. Do not refactor unrelated code.
4. Add or update a test that fails before the fix and passes after.
5. Re-run the whole relevant test suite.

## Writing code
- Match the project's existing style, structure, and tooling.
- Prefer the standard library; add a dependency only when it clearly helps.
- Handle errors at boundaries; keep functions small and testable.
- Run linters/formatters the project already uses (ruff, eslint, prettier).

## Tools available
- `git log`, `git blame`, `git bisect` to find regressions.
- `grep`/`rg` to locate symbols; read tests to learn intended behavior.
- Never commit commented-out code or debugging prints.

# Playbook: GitHub repository management

## Auth
- The `gh` CLI and `git` are installed. `GITHUB_TOKEN` is available in the
  environment; `gh` uses it automatically.
- Check state first: `gh auth status`, `git remote -v`, `git status`.

## Safe workflow
- Never push directly to `main`/`master`.
- Create a branch: `git checkout -b feat/<slug>`.
- Commit with a clear message, push, then open a PR:
  `gh pr create --fill` or the `create_pr` tool.
- Use `gh pr checks --watch` to follow CI; `gh run view --log-failed` to debug.
- For issues: `gh issue list`, `gh issue view`, `gh issue comment`.

## Free usage
- Public repos, Actions minutes, Pages, and Issues are free.
- Avoid paid add-ons, private-repo overages, and paid runners.

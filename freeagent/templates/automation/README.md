# Automation starter (GitHub Actions cron)

Runs a Python job on a free schedule using GitHub Actions.

## Test locally
```bash
python scripts/job.py --dry-run
python scripts/job.py
```

## Schedule it
1. Push this repo to GitHub.
2. Edit `.github/workflows/scheduled.yml` to set your cron time.
3. Actions tab -> scheduled-job -> Run workflow to test.
4. Add secrets under Settings -> Secrets and actions, then read them via
   `env:` (never hardcode secrets).

## Free-tier notes
- Public repositories get generous free Actions minutes; scheduled runs on
  short jobs are effectively free. Keep the job short.
- Avoid paid runners and paid add-ons.

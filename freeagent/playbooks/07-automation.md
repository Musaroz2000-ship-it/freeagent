# Playbook: automation

## Free schedulers
- GitHub Actions cron (`.github/workflows/*.yml`) — free minutes, best for
  scheduled jobs tied to a repo. Use `on: schedule: - cron: "0 9 * * *"`.
- Local `cron` or a `systemd` timer for machine-local jobs.
- Cloudflare Workers Cron Triggers free tier for always-on serverless jobs.

## Writing reliable automations
- Make jobs idempotent and safe to re-run.
- Log clearly and exit non-zero on failure so runs are visible.
- Read secrets from repository/environment secrets, never from the file.
- Add a manual `workflow_dispatch` trigger for testing.
- Keep runtime short to stay within free minutes.

## Verify
- Run the script once locally with a dry-run flag before scheduling.
- Trigger the workflow manually and read the logs.

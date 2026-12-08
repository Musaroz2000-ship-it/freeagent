# Running Free-Ares as a long-running service

`scripts/serve.sh` starts the web server with the cloud computer enabled. It
reads `E2B_API_KEY` from the environment, refuses to start when the key is
missing, and defaults to `FREEAGENT_CLOUD_BACKEND=e2b`, port `12000` and
`--data-dir ./data`.

## The agent runtime is not a host

A server started inside an OpenHands agent runtime lives exactly as long as
that runtime:

- PID 1 is the agent server itself; there is no systemd, supervisor or cron to
  restart anything.
- The sandbox is reaped when idle (`OH_RUNTIME_IDLE_TIMEOUT_SECONDS`, 1200 s on
  Cloud) and stopped when the conversation ends. The filesystem survives; the
  processes do not.
- Secrets are injected into a single command by the platform. A process started
  later — or restarted after the sandbox wakes up — has no key, so it would come
  back with the cloud computer disabled.
- Canvas sidecars are deployment-owned by design: the platform connects to a
  service, it does not supervise one.

So there is no in-runtime way to autostart Free-Ares or to restart it after the
sandbox is recycled. Use one of the options below for a real service.

## Option 1 — Render with a persistent disk

`render.yaml` is a free demo: a free web service has an ephemeral filesystem,
so it loses the database, the projects and the E2B meter on every deploy,
restart and idle spin-down. For real data use `render.production.yaml` (paid
instance, 5 GB disk at `/data`): copy it over `render.yaml` on a dedicated
branch and point a Blueprint at that branch, then import it at
<https://dashboard.render.com/blueprints>. Set `E2B_API_KEY` (and the other
`sync: false` values) in the dashboard — the blueprint only names them. Render
starts the container on deploy, restarts it after a crash, polls `/api/health`,
and honours `PORT`. See `docs/hosting-storage.md` for what the disk holds and
how to back it up.

## Option 2 — Docker

```bash
install -m 600 /dev/null /etc/freeagent.env
printf 'E2B_API_KEY=%s\n' "$E2B_API_KEY" >> /etc/freeagent.env   # once, by hand

docker run -d --name free-ares --restart unless-stopped \
  --env-file /etc/freeagent.env \
  -e FREEAGENT_CLOUD_BACKEND=e2b \
  -v freeagent-data:/data \
  -p 8000:8000 free-ares
```

`--restart unless-stopped` covers crashes and host reboots; the Docker daemon
starts the container on boot.

## Option 3 — systemd on a VM

`/etc/systemd/system/free-ares.service`:

```ini
[Unit]
Description=Free-Ares
After=network-online.target

[Service]
Type=simple
User=freeagent
WorkingDirectory=/opt/freeagent
EnvironmentFile=/etc/freeagent.env
Environment=FREEAGENT_CLOUD_BACKEND=e2b
Environment=FREEAGENT_HOST=0.0.0.0
Environment=FREEAGENT_PORT=8000
ExecStart=/opt/freeagent/scripts/serve.sh
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
```

```bash
systemctl daemon-reload && systemctl enable --now free-ares
```

Keep `/etc/freeagent.env` at mode 0600 and owned by root; `scripts/serve.sh`
never writes the key anywhere.

## Inside the agent runtime (development only)

```bash
E2B_API_KEY=... ./scripts/serve.sh
```

The command names the secret, so All Hands injects its value. The server stops
when the runtime is reaped; restart it the same way after the sandbox wakes up.

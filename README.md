# AI Stack

Docker Compose stack: Unsloth Studio (ROCm) serves the models, Hermes Agent uses Studio's OpenAI-compatible API, and agentgateway offers an optional gateway in front of Studio.

Studio loads one model at a time. Switch models from the Studio UI.

## Prerequisites

- Docker with Compose v2
- AMD GPU (`/dev/kfd`, `/dev/dri`) and an SSH public key (optional, for container SSH)

## Setup

1. Create the env file and the local folders:

   ```bash
   cp .env.example .env
   mkdir -p workspace hermes-data
   cp config.example.yaml hermes-data/config.yaml
   ```

2. Fill in the host values and secrets:

   ```bash
   sed -i "s/^VIDEO_GID=.*/VIDEO_GID=$(getent group video | cut -d: -f3)/" .env
   sed -i "s/^RENDER_GID=.*/RENDER_GID=$(getent group render | cut -d: -f3)/" .env
   sed -i "s/^PUID=.*/PUID=$(id -u)/; s/^PGID=.*/PGID=$(id -g)/" .env
   sed -i "s|^SSH_KEY=.*|SSH_KEY=\"$(cat ~/.ssh/id_ed25519.pub)\"|" .env
   sed -i "s/^HERMES_DASHBOARD_SECRET=.*/HERMES_DASHBOARD_SECRET=$(openssl rand -hex 32)/" .env
   sed -i "s/^API_SERVER_KEY=.*/API_SERVER_KEY=$(openssl rand -hex 32)/" .env
   ```

   Then set `UNSLOTH_STUDIO_PASSWORD`, `JUPYTER_PASSWORD` and `HERMES_DASHBOARD_PASSWORD` in `.env`.

## Start

1. Start Studio:

   ```bash
   docker compose up -d unsloth-studio
   ```

2. Open http://localhost:8000, sign in as `unsloth`, and load a model (**Select model**).
3. Create an API key under **Settings > API** and put it in `.env` as `UNSLOTH_API_KEY`. It is shown only once.
4. Set `model.default` in `hermes-data/config.yaml` to the id returned by:

   ```bash
   set -a; source .env; set +a
   curl -H "Authorization: Bearer $UNSLOTH_API_KEY" http://localhost:8000/v1/models
   ```

5. Start everything:

   ```bash
   docker compose up -d
   ```

## Access

| Service | URL |
|---|---|
| Unsloth Studio | http://localhost:8000 |
| JupyterLab | http://localhost:8888 |
| SSH | `ssh -p 2222 root@localhost` |
| Hermes dashboard | http://localhost:9119 |
| Hermes webapp | http://localhost:9120 |
| Hermes API | http://localhost:8642/v1 |
| agentgateway (OpenAI-compatible) | http://localhost:4000/v1 |
| agentgateway UI | http://localhost:4001/ui |
| Opensky | host display (no URL, see below) |

Ports are bound to `127.0.0.1`. Set `UNSLOTH_BIND=0.0.0.0` in `.env` to expose Studio, Jupyter and SSH on the LAN, `HERMES_BIND=0.0.0.0` for the Hermes API and dashboards, and `AGENTGATEWAY_BIND=0.0.0.0` for agentgateway. The gateway and its UI have no authentication, so do not expose them on an untrusted network.

## Verify

```bash
docker compose ps
docker compose exec hermes sh -c 'curl -s -H "Authorization: Bearer $UNSLOTH_API_KEY" http://unsloth:8000/v1/models'
```

Hermes must run its own tools. If tool calls never execute, Studio's server-side tools are intercepting them and need to be off (`--disable-tools`).

## Change the model

Load another model in Studio, then in Hermes run `/model custom`, or update `model.default` in `hermes-data/config.yaml` and run `docker compose restart hermes`.

## Configure Hermes

Edit `hermes-data/config.yaml` (and `hermes-data/.env` for provider keys or messaging tokens), then:

```bash
docker compose restart hermes
```

## Telegram

1. Create a bot with [@BotFather](https://t.me/BotFather) and note the token. Get your numeric user ID from [@userinfobot](https://t.me/userinfobot).
2. Add these values to the project `.env` file next to `docker-compose.yml` (replace the example values):

   ```bash
   TELEGRAM_BOT_TOKEN=123456789:ABCdefGHIjklMNOpqrSTUvwxYZ
   TELEGRAM_ALLOWED_USERS=123456789
   ```

3. Recreate Hermes so Compose passes the updated environment into the container: `docker compose up -d --force-recreate hermes`.

`TELEGRAM_ALLOWED_USERS` is required: without it the gateway denies every user. Hermes uses polling, so no inbound port is needed.

## agentgateway

[agentgateway](https://agentgateway.dev/docs/standalone/latest/documentation/setup/install/docker/) is an LLM/MCP proxy. Here it forwards OpenAI-compatible requests on `:4000` to Studio (`http://unsloth-studio:8000/v1`) and adds request logs and analytics. Studio and Hermes work without it.

| Path | Purpose |
|---|---|
| `agentgateway/config.yaml` | Gateways (`4000` LLM, `4001` UI), the `copilot/*` and Studio model routes, SQLite location. Contains no secrets. |
| `agentgateway/data/` | SQLite database (analytics, logs). Git-ignored. |

The upstream key comes from `UNSLOTH_API_KEY` in `.env` (referenced as an environment variable in the config, never written into it). The client-supplied `model` is forwarded unchanged, so use the id Studio reports. The gateway's own `GET /v1/models` only returns a wildcard.

Models prefixed with `copilot/` (for example `copilot/gpt-4.1`) go to GitHub Copilot instead. Set `GH_COPILOT_TOKEN` in `.env`; it must be a credential the Copilot API accepts. Also set `AGENTGATEWAY_SESSION_KEY` (`openssl rand -hex 32`); Compose refuses to start the gateway without it.

```bash
docker compose up -d agentgateway          # start (Studio is not restarted)
docker compose stop agentgateway           # stop
docker compose up -d --force-recreate agentgateway   # apply .env, image tag or port changes
```

Config edits to `agentgateway/config.yaml` (except the top-level `config:` block) are picked up without a restart. The file is mounted writable, so changes saved from the UI rewrite it; keep secrets in `.env` and reference them as environment variables. Hermes reaches the gateway through the `agentgateway-hybrid-completions` (`chat_completions`) and `agentgateway-hybrid-responses` (`codex_responses`) providers in `hermes-data/config.yaml`, both at `http://agentgateway:4000/v1`. The `unsloth` provider still calls Studio directly.

Test and troubleshoot:

```bash
docker compose logs -f agentgateway
curl -s -o /dev/null -w '%{http_code}\n' http://localhost:4001/ui
docker run --rm --network unsloth_default curlimages/curl -s -o /dev/null -w '%{http_code}\n' http://agentgateway:15021/healthz/ready
curl http://localhost:4000/v1/chat/completions -H 'Content-Type: application/json' \
  -d '{"model":"<id from Studio /v1/models>","messages":[{"role":"user","content":"hi"}]}'
```

- `connection refused` / `upstream connection failed`: Studio is down or has no model loaded.
- Upstream `401`: `UNSLOTH_API_KEY` (or `GH_COPILOT_TOKEN` for `copilot/*`) is empty or wrong in `.env`; recreate the container after fixing it.
- `400 Authorization header is badly formatted` on `copilot/*`: `GH_COPILOT_TOKEN` is empty.
- Startup error `environment variable not found`: the config references a variable that the Compose service does not pass. This also applies to comments, so avoid writing a dollar sign in them.
- The image has no shell, so there is no container healthcheck. Use the readiness URL above (port `15021`, internal only).
- The admin interface on `:15000` is loopback inside the container and is not published.

## Opensky (optional, host desktop)

[Opensky](https://github.com/saadkamal/opensky) is an Electron desktop agent: it opens apps, points, clicks, scrolls and types on the desktop from voice or text. Here it runs from the pinned Linux `tar.gz` release (`.env` `OPENSKY_VERSION`, default `0.9.0`, verified against upstream `SHA256SUMS` at build time) against the **host display** — there is no web UI and no published port. The service is in the `opensky` profile, shares this stack's network, and runs as `PUID`/`PGID` with no privileged mode and no Docker socket. It is Wayland-only (Electron is started with `--ozone-platform=wayland`; no X11 socket or `DISPLAY` is passed in), mounts `/run/user/${PUID}` at the same path (Wayland socket, PipeWire/PulseAudio, D-Bus session), and adds `CAP_SYS_ADMIN` so Electron's sandbox zygote can create its namespaces inside the container (the Dockerfile also sets `chrome-sandbox` to `root:root` mode `4755`; keep the sandbox enabled). It keeps its profile in the `opensky-data` volume, so settings and sign-ins survive `docker compose down`.

> **Test this on KDE Plasma Wayland before trusting it.** The window opens under native Wayland in this setup, but desktop control from a container is not an upstream-tested path: the KDE portal/input paths still have to prove themselves with the checks below. Close private windows first, open a blank document, and try the built-in commands in order: `label Hello`, `screenshot`, `type Hello`, then scrolling. Press **Stop** (or Esc) if a click lands off target. The sandbox is part of this setup (see above); note what fails in the logs instead of disabling it.

Start it manually once the KDE session is up and a vision/tool-calling model is loaded in Studio:

```bash
docker compose --profile opensky build opensky
docker compose --profile opensky up -d opensky
docker compose logs -f opensky
```

In Opensky setup, choose **Connect your own server** and enter `http://agentgateway:4000/v1` (or `http://unsloth-studio:8000/v1`), then pick that server's vision/tool-calling model. The gateway path uses `AGENTGATEWAY_VIRTUAL_KEY` from `.env` if the setup asks for a key. The service has no auto-restart on purpose: the host graphical session must already be running. Stop it with `docker compose --profile opensky stop opensky`.

Troubleshooting:

- **No window, or a blank window**: check `docker compose logs opensky`, and that `WAYLAND_DISPLAY` in the shell (or `.env`) matches the KDE session (`echo $WAYLAND_DISPLAY`, usually `wayland-0` or `wayland-1`). `drmGetDevices`/dmabuf errors and a missing system D-Bus socket can appear in the log while the window still renders (software fallback, `/dev/dri` is not passed in).
- **Startup aborts on the sandbox**: `chrome-sandbox` not owned by root / mode `4755`, or “Failed to move to new namespace” from the zygote. Rebuild the image (the Dockerfile sets the setuid helper) and keep `cap_add: [SYS_ADMIN]` on the service; do not work around it with `--no-sandbox`.
- **Click, typing or screenshot fails**: run **Settings → Access → Test everything** in Opensky and approve any KDE portal permission dialog. Record which of the checks pass; that result decides whether the KDE portal/input path is usable here. This service is Wayland-only and passes no X11 socket.
- **No microphone**: the runtime-dir mount is missing or stale — recreate the container after logging into KDE (`docker compose up -d --force-recreate opensky`).
- **Links in the app do nothing**: external links go through `xdg-open` inside the container, which has no browser. The service sets `BROWSER` to a small portal opener (`opensky/portal-open.sh`, installed as `/usr/local/bin/opensky-open`) so links open in the host browser through the session portal; if they ever stop working, check that the session D-Bus/portal is reachable from the container.

To update, bump `OPENSKY_VERSION` in `.env`, then rebuild and recreate. The `opensky-data` volume (and `docker compose down`) keep the profile; remove the volume explicitly to reset setup.

## Generate the Copilot chat models

`scripts/copilot/render_chat_models.py` builds `chatLanguageModels.json` (in the project root, written with mode `600`) from the models reported by agentgateway and Studio:

- `copilot/*` models from `http://localhost:4000/v1/models`, split into "Gateway - Copilot (Completions)" and "Gateway - Copilot (Responses)" (`gpt-*` models use the Responses API).
- Chat models from Studio at `http://localhost:8000/v1/models`, excluding non-chat tasks, as "Gateway - Local Unsloth (Completions)".

The script needs `AGENTGATEWAY_VIRTUAL_KEY` (from `.env` or the environment) and, optionally, `UNSLOTH_API_KEY`. Run it with the stack up:

```bash
python3 scripts/copilot/render_chat_models.py
```

Options: `--gateway-url` (env `AGENTGATEWAY_API_URL`), `--unsloth-url` (env `UNSLOTH_API_URL`), `--output`, `--env-file`. If a service returns no models, the script exits with an error and leaves the existing output unchanged. The output contains the virtual key, so keep it out of version control.

## Update

Set `HERMES_IMAGE_TAG` in `.env` for Hermes (and `AGENTGATEWAY_IMAGE_TAG` for agentgateway), then:

```bash
docker compose pull
docker compose up -d
```

## Stop and logs

```bash
docker compose logs -f
docker compose down
```

Models, Studio data and Hermes data live in `~/.cache/huggingface`, the `unsloth-studio` volume and `hermes-data/`, so `down` does not delete them.

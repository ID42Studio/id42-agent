# Installation

## Prerequisites

- Linux or another host that runs Docker Engine, Docker Compose 2.33.0 or newer, and Docker Buildx 0.17.0 or newer. The image build uses `additional_contexts: service:nanobot-upstream`. Compose 2.26 fails that build with `stat service:nanobot-upstream`. Compose refuses the build when Buildx is missing or older than 0.17.0 (`compose build requires buildx 0.17.0 or later`). Init and doctor refuse an older Compose or Buildx
- Python 3.11 or newer on the host, used only by `scripts/bootstrap.sh` and `scripts/doctor.sh`
- Git available to the Docker daemon (the image build clones the pinned nanobot commit and the pinned id42-work commit)
- An Ollama server. See [ollama.md](ollama.md) before the first init
- Optional: a Telegram bot token and your numeric user id. See [telegram.md](telegram.md)

The agent runs inside the image. You do not install nanobot on the host.

## Configure

```bash
cp .env.example .env
chmod 600 .env
```

Set `OLLAMA_MODEL` to a model you have already pulled (`ollama list`). Leave `TELEGRAM_ENABLED=false` until the bot token and allowlist are filled in. Leave `ID42_WORK_ENABLED=false` until you have read [ID42 Work](id42-work.md).

`NANOBOT_WEB_TOKEN` may stay empty. Init generates a 32-byte hex token, writes it to `.env`, and does not print it.

## Initialize and start

```bash
make init
make up
```

Equivalent commands:

```bash
./scripts/bootstrap.sh
docker compose up -d nanobot-gateway
```

The first `make init` builds the image from `https://github.com/HKUDS/nanobot.git` at commit `0dc8679edcc6061fbcdf3de13c7e16000e9d1b65` with build arg `NANOBOT_CHANNELS=telegram`, then installs id42-work v0.1.0 (`id42-work[mcp,postgres,web]`) at commit `2db8eaf27c896b5fa9c48e90a511b82171c0cfca`. That build is the slow step (WebUI compile and Python dependencies). Later inits reuse the local images `id42-agent-nanobot:0.4.2` and `id42-agent-work:0.2.0`. `make build` is `docker compose build nanobot-upstream nanobot-gateway id42-work`.

Init then:

1. Refuses to continue if `OLLAMA_MODEL` is empty, the Ollama URL is not an `http(s)` URL ending in `/v1`, or Telegram is enabled without a token and an explicit allowlist.
2. Renders `config.json` into the `nanobot-data` volume only when that file is absent.
3. Copies `workspace/AGENTS.md`, `workspace/SOUL.md`, `workspace/USER.md`, and `workspace/skills/README.md` if those paths are absent.
4. Asks the nanobot package inside the image to load the file. If that load fails, init deletes `config.json` so the next attempt can rewrite it.

A second init prints that `config.json` already exists and leaves it, including later WebUI edits.

## Open the WebUI

The password is the `NANOBOT_WEB_TOKEN` line in `.env`.

```bash
# local machine
xdg-open http://127.0.0.1:8765   # or open that URL yourself
```

From another computer, tunnel rather than publishing the port:

```bash
ssh -L 8765:127.0.0.1:8765 -L 18790:127.0.0.1:18790 user@host
```

Then open `http://127.0.0.1:8765` on your computer.

## Open the operator UI

This is the ID42 Work page for approvals and reconciliation. It is not the nanobot WebUI. Leave it off until you need it.

Put a long random value in `.env` as `ID42_WORK_WEB_TOKEN`, or point `ID42_WORK_WEB_TOKEN_FILE` at a mode `0600` file inside the container. Then:

```bash
docker compose --profile id42-work-web up -d id42-work-web-publish
```

Open `http://127.0.0.1:8767/`. Sign in with that token and actor id `id42-operator`. Approvals are on the home page. Uncertain calls are on `/reconcile`. Approve, reject, applied, not-applied, and abandon do the same work as `scripts/work-approve.sh` and `scripts/work-reconcile.sh`. From another computer, use `ssh -L 8767:127.0.0.1:8767 user@host` and open the same URL locally.

Odoo and GitHub are installed and off. Set `ID42_WORK_ODOO_ENABLED` or `ID42_WORK_GITHUB_ENABLED`, an allow-list, and a mode `0600` credential file before the first init if the MCP server should see them. See [id42-work.md](id42-work.md).

## Check

```bash
curl --fail http://127.0.0.1:18790/health
make doctor
make status
```

`make doctor` checks Docker, `.env`, loopback port bindings, `/health`, that the ID42 Work store is writable and mounted in the id42-work container, which storage backend is active, and that backend's connectivity. SQLite opens the file on the volume. Postgres must answer, and its container must not publish a host port. It never prints the database URL. It checks that the socket bridge reaches id42-work and lists `echo`, `note`, and `note.list`, that the gateway cannot see the store, that doctor reports id42-agent 0.2.0 and that `/opt/id42-agent/VERSION` and the label `org.opencontainers.image.version` match the host `VERSION` file, that the image pin matches id42-work v0.1.0 (`2db8eaf27c896b5fa9c48e90a511b82171c0cfca`), that the authority key file is absent or mode `0600` owned by the work user, that `id42-work approvals` and `id42-work reconcile` run in the id42-work container, Ollama from inside the gateway container, and (only when Telegram is enabled) `getMe` plus the allowlist. It never prints the bot token, the WebUI token, the operator UI token, or the authority key. It warns when `.env` still has an inline secret and names the variable. It warns if `config.json` contains one of those values. The warning does not print the value.

## Stop

```bash
make down
# or
docker compose down
```

The named volumes remain. To delete config, sessions, memory, and the ID42 Work store as well:

```bash
docker compose down -v
```

## Optional Ollama container

The default is an Ollama you already run on the host. To run Ollama in Compose instead, set this in `.env` **before** the first init:

```bash
OLLAMA_BASE_URL=http://ollama:11434/v1
```

Then:

```bash
docker compose --profile ollama up -d
make init
make up
docker compose --profile ollama exec ollama ollama pull "$OLLAMA_MODEL"
```

The Ollama port is published on `127.0.0.1:11434` only. Pull models through `docker compose exec` or through that loopback port. Do not change the mapping to `0.0.0.0`.

## Upgrade an existing volume

An install from before the id42-work container split keeps `id42-work-data` owned by uid 1000, and `config.json` may still name `id42-work mcp serve` with an `env` map. Rebuild and start. Do not delete the volumes.

```bash
docker compose build nanobot-upstream nanobot-gateway id42-work
docker compose down
docker compose up -d
```

`down` without `-v` keeps `nanobot-data`, `id42-work-data`, and `id42-postgres-data`. The id42-work entrypoint chowns that store to uid 1001 (`id42work`) and leaves file modes alone. The gateway entrypoint rewrites `tools.mcpServers.id42-work` to `/app/.venv/bin/python -m id42_agent.mcp_bridge` and drops the `env` map. Factory, storage, and secret paths that lived only in that map must be in `.env` (`ID42_WORK_FACTORY`, `ID42_WORK_PYTHONPATH`, `ID42_WORK_STORAGE`, `ID42_WORK_DATABASE_URL` or `ID42_WORK_DATABASE_URL_FILE`, `ID42_WORK_AUTHORITY_KEY_PATH`). The Postgres hostname stays `postgres`. A custom key path has to be a mount on the id42-work service, not on the gateway. `scripts/work-approve.sh`, `scripts/work-reconcile.sh`, and `scripts/work-rotate-key.sh` run in the id42-work container. After the first start, restart the gateway if you restarted only id42-work, so nanobot opens the socket again.

## Where the keys come from

Every value written into `config.json` is an upstream nanobot field at the pinned commit. The table is in [architecture.md](architecture.md#keys-bootstrap-writes). `.env` names such as `OLLAMA_MODEL` and `TELEGRAM_BOT_TOKEN` belong to id42-agent. They are not nanobot environment variables.

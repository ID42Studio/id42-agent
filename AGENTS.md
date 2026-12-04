# Contributors

This file is for people changing the id42-agent repository. It is not the workspace file nanobot loads. That one is `workspace/AGENTS.md` and is copied into the data volume on first boot.

## Pin

Runtime commits stay on HKUDS/nanobot `v0.4.2` / `0dc8679edcc6061fbcdf3de13c7e16000e9d1b65` until an intentional bump. Do not point Compose at `main`. When bumping, read the upstream release notes, re-check every key in `docs/architecture.md`, and update `NOTICE`.

There is no official nanobot image. Build the upstream Dockerfile. The build arg `NANOBOT_CHANNELS` defaults to `whatsapp` upstream. This distribution sets `telegram`.

## Config keys

Do not invent nanobot settings. A key may be written into `config.json` only when it exists at the pinned commit. Add the file and line to the table in `docs/architecture.md` in the same change. id42-agent names in `.env` (`OLLAMA_MODEL`, `TELEGRAM_ENABLED`, and the others in `.env.example`) are local. They must be rendered into real upstream fields, not passed through as if nanobot understood them.

`v0.4.2` has no `doctor` command, no working `serve`, no `NANOBOT_API_KEY`, and no port `8900`. Do not document those as if they were on this pin.

## id42-work

id42-work v0.1.0 (`id42-work[mcp,postgres,web]`) is installed into `/opt/id42-work/venv`, not into `/app/.venv`. nanobot v0.4.2 requires `mcp<2`. id42-work requires `mcp>=2.3`. The `postgres` extra (`psycopg`) and the `web` extra stay in that same virtualenv. The console script on `PATH` is `/usr/local/bin/id42-work`. Do not install either extra into the nanobot virtualenv. The pin and the build arg `ID42_WORK_REF` are in `Dockerfile.work` and `docker-compose.yml`. The virtualenv is not in the gateway image. The operator UI is the Compose profile `id42-work-web`. It is off unless that profile is started. It uses the same store and the same authority key. `id42-work web serve` binds `127.0.0.1:8768` inside the container. `docker/web-entrypoint.sh` forwards port 8767 on the operator network only. `id42-work-web-publish` is the container Compose publishes on `127.0.0.1`. The token is `ID42_WORK_WEB_TOKEN` or `ID42_WORK_WEB_TOKEN_FILE`. It is not an argument and it is not written into `config.json`. A new render stores `${NANOBOT_WEB_TOKEN}` and `${TELEGRAM_BOT_TOKEN}` for the nanobot fields that have no file. It does not store the database URL, connector secrets, or their file paths. Those stay in the id42-work container. `id42-work-odoo` and `id42-work-github` are installed in the same virtualenv, pinned by `ID42_WORK_ODOO_REF` and `ID42_WORK_GITHUB_REF`. The factory imports and registers them only when `ID42_WORK_ODOO_ENABLED` or `ID42_WORK_GITHUB_ENABLED` is true. Connector input and output models live at module level in `docker/id42_agent/connectors.py` so a later process can load a stored execution. Reads are autonomous. Writes are supervised: Odoo create, write, and chatter post, and GitHub issue create, issue comment, and label add. Issue and pull list/get are autonomous. `github.pull.comment`, unlink, merge, push, and delete stay unregistered. `ID42_WORK_ODOO_MESSAGE_MODELS` defaults to the write models. Allow-lists are checked when the execution starts and again inside the connector. The execution actor is not given approve or reconcile grants for those works. Docker Compose 2.33.0 or newer and Docker Buildx 0.17.0 or newer are required (`additional_contexts: service:nanobot-upstream`; Compose 2.26 fails with `stat service:nanobot-upstream`; Compose build requires buildx 0.17.0 or later). `NANOBOT_WEB_PORT` and `NANOBOT_GATEWAY_PORT` change the published host ports. The process inside the container still binds 8765 and 18790.

The default factory is `id42_agent.mcp_host:server`. `ID42_WORK_STORAGE` selects the backend: empty or `sqlite` (the default) uses SQLite at `/var/lib/id42-work/work.sqlite`. `postgres` uses `PostgresStorage` and `ID42_WORK_DATABASE_URL`, or `ID42_WORK_DATABASE_URL_FILE` when the URL is unset, with the Compose profile `postgres`. One HMAC key file stays at `/var/lib/id42-work` on the `id42-work-data` volume for either backend, outside the workspace and outside any home directory. Do not mount that store into the workspace. The key file is `/var/lib/id42-work/authority.key` unless `ID42_WORK_AUTHORITY_KEY_PATH` is an absolute path. The factory creates it on first use, mode `0600`. The MCP server, `scripts/work-approve.sh`, `scripts/work-reconcile.sh`, and `scripts/work-rotate-key.sh` must keep working with either backend and must use that same key file. `scripts/work-rotate-key.sh` retires the current key and prints only the new key id. `id42_agent.mcp_stub:server` is the empty in-memory factory and does not use the key file. Approvals and reconciliation are not MCP tools. `scripts/work-approve.sh` runs `id42-work approvals` in the id42-work container for that default factory, with `--actor id42-operator`. `approve` adds `--resume`. `scripts/work-reconcile.sh` runs `id42-work reconcile` the same way. The command seals only `reconcile:<work_id>`. Pass `--resume` only when the caller sets it. Doctor reports the active backend and checks connectivity without printing the database URL.

## First boot

`scripts/bootstrap.sh` may create `config.json` only when it is missing. It must not overwrite a file the WebUI has edited. If you add a field, existing volumes keep the old file until the operator edits it or deletes it.

The wrapper `docker/entrypoint.sh` must keep refusing to start without that file. Upstream bootstrap would otherwise write a config with `tools.exec.enable` left at its default `true` and `tools.restrictToWorkspace` left at `false`. When id42-work is enabled, that wrapper and `id42_agent.exec_lock` keep `tools.exec.enable` and `tools.cliApps.enable` false. A WebUI save cannot turn them on. Do not drop that lock. The server is uid 1001 in another container, and a gateway shell can still read the session and speak MCP.

## Secrets

Do not commit `.env`, session stores, memory, or a copied data volume. Scripts must not print `NANOBOT_WEB_TOKEN`, `ID42_WORK_WEB_TOKEN`, `TELEGRAM_BOT_TOKEN`, `ID42_WORK_DATABASE_URL`, `ID42_POSTGRES_PASSWORD`, authority key bytes, or actor credentials. Do not pass those values as process arguments.

## Checks

```bash
shellcheck -x -s bash scripts/bootstrap.sh scripts/doctor.sh scripts/smoke-test.sh scripts/work-approve.sh scripts/work-reconcile.sh scripts/work-rotate-key.sh scripts/lib/common.sh
shellcheck -s sh docker/entrypoint.sh docker/web-entrypoint.sh docker/web-publish-entrypoint.sh docker/work-entrypoint.sh docker/seed-volume.sh
docker compose --env-file .env.example config --quiet
docker compose --env-file .env.example --profile postgres config --quiet
docker compose --env-file .env.example --profile id42-work-web config --quiet
docker compose --env-file .env.example --profile postgres --profile id42-work-web config --quiet
docker compose --env-file .env.example -f docker-compose.yml -f docker/compose.nobuild.yml config --quiet
./scripts/smoke-test.sh
```

`make test` runs the smoke test. The smoke test builds the image, boots a gateway with a dummy model URL, and requires `GET /health` to report ready. It keeps that SQLite run, then starts the `postgres` profile and checks one cross-process approval and one reconciliation. Both backends also SIGKILL a governed note append and a validation phase and recover them. It does not call a real Ollama or Telegram.

## License

Original files are Apache-2.0. nanobot stays MIT. Keep `NOTICE` with any distribution that includes the upstream program. Do not relicense nanobot.

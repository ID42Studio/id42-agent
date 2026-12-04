# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.2.0] - 2026-12-04

id42-agent `0.2.0` is recorded in `VERSION`, in the image labels
`org.opencontainers.image.version` on the gateway and work images, in the
local image tag `id42-agent-work:0.2.0`, and in `scripts/doctor.sh` (via the
`VERSION` file). The gateway image build still refuses a `VERSION` file that
does not match that label. When the gateway is running, doctor requires
`/opt/id42-agent/VERSION` and the container label to match the host
`VERSION` file.

### Security

- While id42-work is enabled, `tools.exec.enable` and `tools.cliApps.enable`
  are forced off at startup and again whenever nanobot loads or saves
  `config.json`. A WebUI save cannot turn them back on.
  `NANOBOT_TOOLS__EXEC__ENABLE` and `NANOBOT_TOOLS__CLI_APPS__ENABLE` are
  ignored. The entrypoint runs `id42_agent.exec_lock --apply`. A `.pth` hook
  in the nanobot virtualenv rejects WebUI saves that enable those tools and
  denies `exec`, `run_cli_app`, and `rg`. File tools cannot read the
  authority key, its lock, or the connector secret files, and cannot modify
  the program files that hold the lock. Doctor fails when the shell is
  enabled together with id42-work. (PR #16)
- The id42-work server runs in its own container, image
  `id42-agent-work:0.2.0`, as uid 1001. The gateway image no longer contains
  `/opt/id42-work`. The authority key, the secret files, the notes log, and
  the SQLite file are mounted only in the id42-work container. Postgres is
  on the `id42-db` network, which the gateway does not join. nanobot reaches
  the server through a Unix socket on the `id42-mcp` volume at
  `/run/id42-mcp`, via `id42_agent.mcp_bridge`. The gateway command is the
  socket bridge. An existing `tools.mcpServers.id42-work` block is rewritten
  to that bridge on gateway start, and its `env` map is removed. Operator
  scripts and the operator UI run in the id42-work image as uid 1001. Doctor
  checks that the gateway cannot see the store. The shell lock from PR #16
  stays: a gateway shell can still read the session and speak MCP. (PR #17)

### Changed

- Pin `id42-work-odoo` and `id42-work-github` to their 0.1.0 releases
  (`189d96339d6d507def6c97faa6aefeb275e5f722` and
  `5f169ae117b59e433c2f8928405f8e3c3136ca19`). Both now depend on id42-work
  `v0.1.0`, the same commit this image installs, instead of an untagged
  pre-release commit. (PR #15)

### Upgrading from 0.1.0

Existing installs need a rebuild of both images and one start of `id42-work`
so the data volume is chowned from uid 1000 to uid 1001. Do not use
`docker compose down -v`. See
[installation.md](docs/installation.md#upgrade-an-existing-volume).

```bash
docker compose build nanobot-upstream nanobot-gateway id42-work
docker compose down
# Move any factory, storage, and secret paths that lived only in
# tools.mcpServers.id42-work.env into .env (ID42_WORK_FACTORY,
# ID42_WORK_PYTHONPATH, ID42_WORK_STORAGE, ID42_WORK_DATABASE_URL or
# ID42_WORK_DATABASE_URL_FILE, ID42_WORK_AUTHORITY_KEY_PATH).
docker compose up -d
```

`down` without `-v` keeps `nanobot-data`, `id42-work-data`, and
`id42-postgres-data`. The gateway entrypoint rewrites
`tools.mcpServers.id42-work` to the socket bridge and drops the `env` map.
`scripts/work-approve.sh`, `scripts/work-reconcile.sh`, and
`scripts/work-rotate-key.sh` now run inside the id42-work container. After
the first start, restart the gateway if you restarted only id42-work, so
nanobot opens the socket again.

## [0.1.0] - 2026-11-28

First release of id42-agent. It is a personal, self-hosted distribution of
[nanobot](https://github.com/HKUDS/nanobot) for one person on one machine.
This repository does not fork nanobot. It pins one upstream commit, builds
that Dockerfile, and adds a tighter Compose file, a first-boot config, and
ID42 Work. nanobot stays MIT. Files written for this distribution are
Apache-2.0. See `NOTICE` and `LICENSE`.

Backup and restore, and a standalone API, are not in this release. Upstream
nanobot `v0.4.2` has no `doctor` command, no working `serve`, no
`NANOBOT_API_KEY`, and no port `8900`.

### Added

- Runtime image built from HKUDS/nanobot `v0.4.2` at
  `0dc8679edcc6061fbcdf3de13c7e16000e9d1b65`, with build arg
  `NANOBOT_CHANNELS=telegram`. There is no official nanobot image. The local
  image name is `id42-agent-nanobot:0.4.2`. Compose also builds a build-only
  base, `id42-agent-nanobot-upstream:0.4.2`, and passes it as
  `additional_contexts: service:nanobot-upstream`.
- id42-agent `0.1.0` is recorded in `VERSION`, in the image label
  `org.opencontainers.image.version`, and in `scripts/doctor.sh`. The image
  build refuses a `VERSION` file that does not match that label. When the
  gateway is running, doctor requires `/opt/id42-agent/VERSION` and the
  container label to match the host `VERSION` file.
- `scripts/bootstrap.sh` (`make init`) may create `config.json` only when it
  is missing, so a later WebUI edit is kept. `docker/entrypoint.sh` refuses
  to start without that file. Upstream bootstrap would otherwise write a
  config with `tools.exec.enable` left at `true` and
  `tools.restrictToWorkspace` left at `false`. The rendered file turns the
  shell tool off and workspace restriction on. A new render stores
  `${NANOBOT_WEB_TOKEN}` and `${TELEGRAM_BOT_TOKEN}` for the nanobot fields
  that have no file, and file paths for the database URL and connector
  secrets. It does not store those secret values. Init does not print the
  WebUI password.
- Named volume `nanobot-data` at `/home/nanobot/.nanobot` for config,
  workspace, sessions, and memory. The workspace seed copies
  `workspace/AGENTS.md`, `workspace/SOUL.md`, `workspace/USER.md`, and
  `workspace/skills/README.md` only into paths that are still absent.
- WebUI on `127.0.0.1:8765` and health on `127.0.0.1:18790`.
  `NANOBOT_WEB_PORT` and `NANOBOT_GATEWAY_PORT` change the published host
  ports. The process inside the container still binds 8765 and 18790.
  `GET /health` is unauthenticated and stays on loopback. The gateway is on
  the `id42-store` network, not the Compose default network, so a container
  on the default network cannot open the WebUI. The WebUI still requires
  `NANOBOT_WEB_TOKEN`. An authenticated session can change upstream settings,
  including `tools.exec.enable`.
- Ollama through `providers.ollama.apiBase`. The default reaches the host
  through `host.docker.internal`. An optional `ollama` Compose profile runs
  a local server. Telegram stays off until a token and an explicit allowlist
  are set. `*` is not accepted as the allowlist.
- `nanobot-cli` under the `cli` profile.
- id42-work v0.1.0 (`id42-work[mcp,postgres,web]`) pinned at
  `2db8eaf27c896b5fa9c48e90a511b82171c0cfca`. That commit sets the package
  version to `0.1.0` (the previous pin `0c082e3e14f259549f0be3807a3dd7d1c6f652e7`
  was `0.1.0rc2`), adds `id42-work --version`, and updates the changelog and
  docs. The image build requires the installed distribution version to be
  `0.1.0`. PyPI is not used. The package is installed into
  `/opt/id42-work/venv` because nanobot `v0.4.2` requires `mcp<2` and
  id42-work requires `mcp>=2.3`. The `postgres` extra (`psycopg`) and the
  `web` extra stay in that virtualenv. `/usr/local/bin/id42-work` is the
  console script. `python` on `PATH` stays the nanobot interpreter.
- The MCP server is off until `ID42_WORK_ENABLED=true`. It is then a stdio
  child of the gateway: `id42-work mcp serve --factory <module:callable>`.
  Nothing is bound to a port, and `--http` is not passed. The default
  factory is `id42_agent.mcp_host:server`. It passes `session_actor`, so
  stdio keeps one sealed actor for the process. `list_works` and
  `list_executions` are paged. It registers `echo`, `note`, and `note.list`.
  `note` is supervised: the side-effecting capability waits for an approval
  the MCP client cannot grant. `id42_agent.mcp_stub:server` is the empty
  in-memory factory and does not use the authority key.
- The authority key file is `/var/lib/id42-work/authority.key` on the named
  volume `id42-work-data`, outside the workspace and outside any home
  directory, unless `ID42_WORK_AUTHORITY_KEY_PATH` is an absolute path. The
  factory creates it on first use, mode `0600`. The same key is used by the
  MCP server, `scripts/work-approve.sh`, `scripts/work-reconcile.sh`, and
  `scripts/work-rotate-key.sh` on either storage backend.
  `scripts/work-rotate-key.sh` retires the current key and prints only the
  new key id. A seal from one process verifies in the next. Doctor accepts a
  missing key file and rejects a symlink, a non-regular file, a mode other
  than `0600`, or the wrong owner.
- Approvals and reconciliation are not MCP tools. `scripts/work-approve.sh`
  runs `id42-work approvals` for the default factory, with
  `--actor id42-operator`. `approve` adds `--resume`.
  `scripts/work-reconcile.sh` runs `id42-work reconcile` the same way and
  seals only `reconcile:<work_id>`. The execution actor is not given approve
  or reconcile grants. The note provider probes `operation_id` when a call
  is `UNCERTAIN`. `id42-work reconcile applied` checks an operator result
  against `CapabilitySpec.result_model` when the capability declares one,
  then dry-runs the executor and requires the mapped value to match the work
  output. A mismatch leaves the call `UNCERTAIN` and the command exits 1.
  The operator UI shows the error and does not change the execution. A
  provider probe is not checked this way. `notes.append` declares that
  model. The payload stays `{"appended": true, "byte_count": N}`.
- SQLite is the default store, at `/var/lib/id42-work/work.sqlite`.
  `ID42_WORK_STORAGE=postgres` selects `PostgresStorage` and
  `ID42_WORK_DATABASE_URL`, or `ID42_WORK_DATABASE_URL_FILE` when the URL is
  unset. The `postgres` Compose profile publishes no host port. Postgres data
  is the volume `id42-postgres-data`. The authority key stays on
  `id42-work-data` for either backend. Doctor reports the active backend and
  checks connectivity without printing the database URL.
- Optional operator UI, Compose profile `id42-work-web`. It is off unless
  that profile is started. It uses the same factory, the same store, and the
  same authority key. `id42-work web serve` binds `127.0.0.1:8768` inside
  the container. `docker/web-entrypoint.sh` forwards port 8767 on the
  `id42-operator` network only. `id42-work-web-publish` is the container
  Compose publishes on `127.0.0.1`. `ID42_WORK_WEB_PUBLISH_PORT` changes the
  host port. The token is `ID42_WORK_WEB_TOKEN` or
  `ID42_WORK_WEB_TOKEN_FILE`. It is not an argument and it is not written
  into `config.json`. The operator subnet defaults to `10.42.76.0/24`
  (`ID42_OPERATOR_SUBNET`).
- Optional connectors `id42-work-odoo` at
  `3797544d8a3580657548d000110915578efe87c3` and `id42-work-github` at
  `2e2a23d8f64d6c2313523bbf7ee24554fb3a4cb3`, installed in the same virtualenv
  and pinned by `ID42_WORK_ODOO_REF` and `ID42_WORK_GITHUB_REF`. The factory
  imports and registers them only when `ID42_WORK_ODOO_ENABLED` or
  `ID42_WORK_GITHUB_ENABLED` is true. Connector input and output models live
  at module level in `docker/id42_agent/connectors.py`, so a later process
  can load a stored execution. Reads are autonomous: `odoo.search`,
  `github.repo.get`, `github.issue.list`, `github.issue.get`,
  `github.pull.list`, and `github.pull.get`. Writes are supervised: Odoo
  create, write, and chatter post (`odoo.create`, `odoo.write`,
  `odoo.message.post`), and GitHub issue create, issue comment, and label
  add (`github.issue.create`, `github.issue.comment`, `github.label.add`).
  `github.pull.comment`, unlink, merge, push, and delete stay unregistered.
  Odoo has no unlink. `ID42_WORK_ODOO_MESSAGE_MODELS` defaults to the write
  models. Allow-lists are checked when the execution starts and again inside
  the connector. A repository or model outside its allow-list is rejected
  before `WAITING_APPROVAL`.
- A new render stores file paths for the Postgres URL, the Odoo key, and the
  GitHub token. An inline secret with no `*_FILE` is written at startup to a
  mode `0600` file under `/var/lib/id42-work/secrets/`, owned by uid 1000.
  Doctor warns about an inline secret and names the variable. It warns when
  `config.json` still contains one of those values. The warning does not
  print the value.
- `scripts/doctor.sh` (`make doctor`) checks Docker, Docker Compose 2.33.0
  or newer, and Docker Buildx 0.17.0 or newer. It does not build the image.
  A missing image is an error that tells the operator to run bootstrap or
  `make build`. It checks `.env`, the configured loopback ports, `/health`,
  the id42-work store, the storage backend, the stdio MCP server, the works
  `configured_work_ids` reports for the current `.env`, the authority key,
  and that `id42-work approvals`, `id42-work reconcile`, and
  `id42-work web serve` are available. With both connectors off, the work
  list is `echo`, `note`, and `note.list`. It does not print
  `NANOBOT_WEB_TOKEN`, `ID42_WORK_WEB_TOKEN`, `TELEGRAM_BOT_TOKEN`,
  `ID42_WORK_DATABASE_URL`, `ID42_POSTGRES_PASSWORD`, authority key bytes, or
  actor credentials.
- `scripts/work-approve.sh`, `scripts/work-reconcile.sh`,
  `scripts/work-rotate-key.sh`, and doctor run the gateway image that is
  already built. They do not ask BuildKit to resolve
  `service:nanobot-upstream` on every `docker compose run`, so they do not
  print provenance or `Image ... Built`. The command still runs when the
  gateway container is stopped and the image exists.
- `./scripts/smoke-test.sh` (`make test`) builds the image, boots a gateway
  with a dummy model URL, and requires `GET /health` to report ready. It
  does not call a real Ollama or Telegram. It keeps that SQLite run, then
  starts the `postgres` profile and checks one cross-process approval and
  one reconciliation. Both backends also SIGKILL a governed note append and
  a validation phase and recover them. `SIGKILL` during `notes.append`
  leaves the execution `RUNNING` and the journal `IN_FLIGHT`. Resume probes
  the note file: `APPLIED` does not append again, and `NOT_APPLIED` retries
  the same operation id once after a new approval. An unreadable note file
  becomes `UNCERTAIN`, and `scripts/work-reconcile.sh applied` or
  `not-applied` resolves it. `SIGKILL` during validation leaves `VALIDATING`
  with a `SUCCEEDED` journal. Resume finishes it without calling
  `notes.append` again. The smoke test also covers a restart that keeps the
  execution, the operator UI sign-in redirect, connector probes with sockets
  blocked, reading a stored connector execution from a second process,
  approval and rejection, authority-key mode `0600`, and key rotation.
- Docker Compose 2.33.0 or newer and Docker Buildx 0.17.0 or newer are
  required. Compose 2.26 fails the build with `stat service:nanobot-upstream`.
  Compose refuses an older or missing Buildx with
  `compose build requires buildx 0.17.0 or later`. Doctor and bootstrap
  refuse the same versions.
- CI runs shellcheck, Compose config (including the `postgres` and
  `id42-work-web` profiles and the no-build overlay), and the smoke test,
  on push and on pull request.

### Security

- Published host ports stay on `127.0.0.1`. The container drops every
  capability except `CHOWN`, `SETGID`, and `SETUID`, and sets
  `no-new-privileges`. The Docker socket and the host home directory are not
  mounted. The operator UI publisher is attached only to `id42-operator`.
  The application container publishes no host port of its own.
- The shell tool is off and workspace restriction is on at first boot.
  Re-enabling the shell is an upstream WebUI setting this distribution does
  not remove. Governed calls from chat still wait for approval. The MCP
  server has no approve, reject, or reconcile tool.

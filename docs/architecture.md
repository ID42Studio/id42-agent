# Architecture

```mermaid
flowchart LR
  user[You on this machine]
  web[WebUI 127.0.0.1:8765]
  health[Health 127.0.0.1:18790]
  gateway[nanobot-gateway]
  volume[(nanobot-data)]
  ollama[Ollama on the host or the ollama profile]
  telegram[Telegram long poll]

  user --> web
  user --> health
  web --> gateway
  health --> gateway
  gateway --> volume
  gateway -->|"socket /run/id42-mcp"| work["id42-work uid 1001"]
  work --> workvol[(id42-work-data)]
  gateway -->|"providers.ollama.apiBase"| ollama
  gateway -.->|optional| telegram
  user -.->|"optional profile"| workui["Operator UI 127.0.0.1:8767"]
  workui --> workvol
  work -.->|"ID42_WORK_STORAGE=postgres"| pg[(Postgres profile)]
  workui -.->|"same URL"| pg
```

`nanobot-gateway` is the upstream image at commit `0dc8679edcc6061fbcdf3de13c7e16000e9d1b65`, started with `gateway`. `docker/entrypoint.sh` refuses to start when `config.json` is missing, rewrites an old stdio MCP block to the socket bridge, then execs upstream `entrypoint.sh`. That script drops to uid 1000 and, because `NANOBOT_DOCKER_BOOTSTRAP=1`, notices the existing file and does not rewrite it (`nanobot/cli/docker_bootstrap.py`). The gateway image does not contain `/opt/id42-work` and does not mount `id42-work-data`.

`id42-work` is a second image, `id42-agent-work:0.2.0`, built from `Dockerfile.work`. It runs as uid 1001. The authority key, the secret files, the notes log, and the SQLite file are mounted only there. Postgres is on `id42-db`, and the gateway is not. nanobot reaches the server through `/run/id42-mcp/mcp.sock` on the `id42-mcp` volume. The gateway command is `/app/.venv/bin/python -m id42_agent.mcp_bridge`. That process copies bytes. It does not import the factory. HTTP was not used: `id42-work mcp serve --http` is bound to `127.0.0.1`, and that transport requires an `Id42-Actor-Credential` header that can only be minted with the authority key.

When `ID42_WORK_ENABLED` is true, or the file already contains `tools.mcpServers.id42-work`, the entrypoint runs `python /opt/id42-agent/id42_agent/exec_lock.py --apply` as uid 1000. That rewrites `tools.exec.enable` and `tools.cliApps.enable` to false and logs why. It then unsets `NANOBOT_TOOLS__EXEC__ENABLE` and `NANOBOT_TOOLS__CLI_APPS__ENABLE` so the process, and an `os.execv` restart, does not see them. A `.pth` in the nanobot virtualenv imports `id42_agent.exec_lock` on every start of that interpreter, including a restart that skips the entrypoint. The hook forces the same flags in `load_config` and `save_config`, rejects a WebUI patch that turns them on, refuses to register `exec`, `run_cli_app`, and `rg`, and denies file-tool reads of the authority key path and the secret files. The lock stays after the container split. A shell in the gateway can still read the session and speak MCP. `/opt/id42-agent` is root-owned and not writable by uid 1000. The id42-work interpreter does not load the `.pth`.

The image directory `/home/nanobot/.nanobot` is owned by uid 1000. With every capability dropped except `CHOWN`, `SETGID`, and `SETUID`, root cannot write that directory. Bootstrap `chown`s it to `nanobot` (the same `CHOWN` capability the upstream entrypoint uses) and writes `config.json` as uid 1000.

`nanobot-cli` is the same image under profile `cli`. Its default command is `status`. Pass another nanobot command as arguments to `docker compose run`.

`ollama` is profile `ollama` and is not started by `make up`.

`id42-work-web` is profile `id42-work-web` and is not started by `make up`. It uses the id42-work image and uid 1001. It runs the operator UI for approvals and reconciliation against the same factory, the same `id42-work-data` volume, and the same authority key. `id42-work web serve` binds `127.0.0.1:8768`. A forwarder in that container listens on port 8767 on the `id42-operator` network. `id42-work-web-publish` is the gateway image, attached only to that network, and is what Docker publishes as `127.0.0.1:8767`. The operator token is set only on `id42-work-web`.

`nanobot-gateway`, `nanobot-cli`, and `ollama` use the `id42-store` network. `id42-work`, `id42-work-web`, and `postgres` use `id42-db`. The gateway cannot resolve `postgres`. `id42-db` is not an internal network, because Odoo and GitHub need egress. They are not on the Compose default network. `nanobot-upstream` stays on the default network so that network exists. `id42-operator` is a separate bridge. Its subnet is `ID42_OPERATOR_SUBNET`, default `10.42.76.0/24`. It is not an internal network: Docker does not publish a host port from an internal network, and the publisher's host map is `127.0.0.1`.

The data directory inside the gateway is `/home/nanobot/.nanobot` (upstream `Dockerfile` `mkdir` and `ENV HOME=/home/nanobot`). The workspace path written into config is `/home/nanobot/.nanobot/workspace`. The ID42 Work volume `id42-work-data` is mounted at `/var/lib/id42-work` only in the id42-work container and the operator UI. SQLite uses `/var/lib/id42-work/work.sqlite` there. The authority key stays on that volume for SQLite and for Postgres. Postgres data, when the profile is enabled, is the named volume `id42-postgres-data`. The socket volume `id42-mcp` is mounted at `/run/id42-mcp` in the gateway and in id42-work. It holds the socket and nothing else.

## Why the rendered file sets the bind addresses

Upstream Docker bootstrap writes `gateway.host` and `channels.websocket.host` as `0.0.0.0`, plus a WebUI secret, and then stops touching the file. Because we pre-create `config.json`, we have to include those fields ourselves. Docker publishes them only on the host loopback. A process bound to `127.0.0.1` inside the container would not receive traffic forwarded to the container's eth0 (`docs/deployment.md` in the upstream tree: Docker port forwarding cannot reach `127.0.0.1` inside a container).

## Keys bootstrap writes

Every key below exists at `0dc8679edcc6061fbcdf3de13c7e16000e9d1b65`. Line numbers refer to that tree. id42-agent env names are not nanobot keys. They are copied into the fields in the last column.

| Written JSON | Upstream definition | id42-agent source |
|---|---|---|
| `agents.defaults.workspace` | `AgentDefaults.workspace`, `nanobot/config/schema.py:180` | fixed path inside the volume |
| `agents.defaults.modelPreset` | `AgentDefaults.model_preset`, `schema.py:181` | constant `primary` |
| `agents.defaults.timezone` | `AgentDefaults.timezone`, `schema.py:204` | `TZ` |
| `agents.defaults.timezoneMode` | `AgentDefaults.timezone_mode`, `schema.py:205` | constant `manual` |
| `providers.ollama` | `ProvidersConfig.ollama`, `schema.py:346` | constant |
| `providers.ollama.apiBase` | `ProviderConfig.api_base`, `schema.py:263` | `OLLAMA_BASE_URL` |
| `modelPresets` | `Config.model_presets`, `schema.py:509-512` | constant object |
| `modelPresets.primary.provider` | `ModelPresetConfig.provider`, `schema.py:160` | constant `ollama` |
| `modelPresets.primary.model` | `ModelPresetConfig.model`, `schema.py:159` | `OLLAMA_MODEL` |
| `modelPresets.primary.maxTokens` | `ModelPresetConfig.max_tokens`, `schema.py:162` | `4096`, as in upstream `docs/providers.md` Ollama example |
| `modelPresets.primary.contextWindowTokens` | `ModelPresetConfig.context_window_tokens`, `schema.py:163` | `32768`, same example |
| `gateway.host` | `GatewayConfig.host`, `schema.py:404` | `0.0.0.0` inside the container |
| `gateway.port` | `GatewayConfig.port`, `schema.py:405` | `18790` |
| `channels.websocket.enabled` | `WebSocketConfig.enabled`, `nanobot/channels/websocket/runtime.py:178` | `true` |
| `channels.websocket.host` | `WebSocketConfig.host`, `websocket/runtime.py:179` | `0.0.0.0` inside the container |
| `channels.websocket.port` | `WebSocketConfig.port`, `websocket/runtime.py:180` | `8765` |
| `channels.websocket.tokenIssueSecret` | `WebSocketConfig.token_issue_secret`, `websocket/runtime.py:186` | the text `${NANOBOT_WEB_TOKEN}`. The gateway resolves it (`runtime_config.py` `_load_runtime_config`, `resolve_env=True`). The value is not written |
| `channels.websocket.websocketRequiresToken` | `WebSocketConfig.websocket_requires_token`, `websocket/runtime.py:189` | `true` |
| `channels.telegram.enabled` | `TelegramConfig.enabled`, `nanobot/channels/telegram/runtime.py:453` | only if `TELEGRAM_ENABLED=true` |
| `channels.telegram.token` | `TelegramConfig.token`, `telegram/runtime.py:454` | the text `${TELEGRAM_BOT_TOKEN}`, resolved the same way. The value is not written |
| `channels.telegram.mode` | `TelegramConfig.mode`, `telegram/runtime.py:455` | `polling` |
| `channels.telegram.allowFrom` | `TelegramConfig.allow_from`, `telegram/runtime.py:456` | `TELEGRAM_ALLOWED_USERS` |
| `tools.restrictToWorkspace` | `ToolsConfig.restrict_to_workspace`, `schema.py:438` | `true` |
| `tools.exec.enable` | `ExecToolConfig.enable`, `nanobot/agent/tools/shell_config.py:11` | `false`. While id42-work is enabled, the entrypoint and `id42_agent.exec_lock` keep this false |
| `tools.cliApps.enable` | `CliAppsToolConfig.enable`, `nanobot/agent/tools/cli_apps_config.py:8` | `false` when `ID42_WORK_ENABLED=true`. Omitted when id42-work is off, so the upstream default stays. The entrypoint also writes false when an existing file has the id42-work server |
| `tools.webuiAllowRemotePackageInstall` | `ToolsConfig.webui_allow_remote_package_install`, `schema.py:448` | `false` |
| `tools.mcpServers.id42-work.command` | `MCPServerConfig.command`, `schema.py:415` | `/app/.venv/bin/python`, only when `ID42_WORK_ENABLED=true`. This is the socket bridge |
| `tools.mcpServers.id42-work.args` | `MCPServerConfig.args`, `schema.py:416` | `-m`, `id42_agent.mcp_bridge`. The factory is not an argument of this command |
| `tools.mcpServers.id42-work.toolTimeout` | `MCPServerConfig.tool_timeout`, `schema.py:422` | `120` |

`channels` accepts channel objects as extra fields (`ChannelsConfig` `extra="allow"`, `schema.py:48`). Camel case is the on-disk form (`nanobot/config_base.py` `alias_generator=to_camel`). Ollama's registry default base is `http://localhost:11434/v1` (`nanobot/providers/registry.py`, provider `ollama`).

Env vars passed through from upstream, not invented here:

| Variable | Where it is read |
|---|---|
| `NANOBOT_DOCKER_BOOTSTRAP` | `entrypoint.sh` (gateway command runs `nanobot.cli.docker_bootstrap` when this is `1`) |
| `NANOBOT_WEB_TOKEN` | `docker_bootstrap.py` when that bootstrap creates the file. The rendered file stores `${NANOBOT_WEB_TOKEN}` and the gateway environment supplies the value |
| `NANOBOT_CHANNELS` | Docker build arg, upstream `Dockerfile` (default `whatsapp`) |

Not set, because they are not part of this pin's Compose path: `NANOBOT_API_KEY`, port `8900`, command `serve`.

`ID42_WORK_REF` is a build arg of `Dockerfile.work`. It is not a nanobot variable. The default is id42-work v0.1.0 (`2db8eaf27c896b5fa9c48e90a511b82171c0cfca`).

## Workspace seed

nanobot reads `AGENTS.md`, `SOUL.md`, and `USER.md` from the workspace (`ContextBuilder.BOOTSTRAP_FILES` in `nanobot/agent/context.py`). It creates missing templates, including a `skills/` directory, without overwriting files that exist (`sync_workspace_templates` in `nanobot/utils/helpers.py`). A skill is a subdirectory of `workspace/skills` containing `SKILL.md` (`SkillsLoader` in `nanobot/agent/skills.py`).

The seed in this repository is copied only while `config.json` is created, and only into paths that are still absent. Built-in skills stay inside the image.

## Health

`GET /health` on `gateway.host`:`gateway.port` returns JSON. HTTP 200 with `ready: true` means the process is up and the websocket channel is running (`nanobot/cli/gateway_runtime.py`). Those listeners stay `8765` (WebUI) and `18790` (health) inside the container. Compose publishes them on `127.0.0.1`. `NANOBOT_WEB_PORT` and `NANOBOT_GATEWAY_PORT` change only the host side. The healthcheck still curls `http://127.0.0.1:18790/health` inside the container. `curl` is installed by the upstream Dockerfile. The image build uses `additional_contexts: service:nanobot-upstream`, which needs Docker Compose 2.33.0 or newer and Docker Buildx 0.17.0 or newer. Compose 2.26 fails with `stat service:nanobot-upstream`. Compose refuses the build when Buildx is older (`compose build requires buildx 0.17.0 or later`).

## ID42 Work

`tools.mcpServers` is `ToolsConfig.mcp_servers` (`schema.py:455`). When `ID42_WORK_ENABLED=true`, bootstrap writes one entry, `id42-work`. `type` and `url` are omitted. A `command` is stdio (`nanobot/agent/tools/mcp.py`). The command is `/app/.venv/bin/python -m id42_agent.mcp_bridge`. The bridge copies that stdio session onto the Unix socket. The id42-work container then runs `id42-work mcp serve --factory <module:callable>` for that connection. Nothing is bound to a TCP port, and `--http` is not passed. `tools.ssrfWhitelist` is left unset because the server is not an HTTP client of the gateway. Factory, storage, and secret settings are not written into this object. They stay in the id42-work service environment.

The package is id42-work v0.1.0, installed from `ID42Studio/id42-work` at `2db8eaf27c896b5fa9c48e90a511b82171c0cfca` into `/opt/id42-work/venv` of the `id42-agent-work` image, with the `mcp`, `postgres`, and `web` extras. The `mcp` extra requires `mcp>=2.3`. The `postgres` extra installs `psycopg` in that same virtualenv. The `web` extra installs the operator UI in that same virtualenv. `id42-work-odoo` and `id42-work-github` are installed in that same virtualenv and stay unregistered until `ID42_WORK_ODOO_ENABLED` or `ID42_WORK_GITHUB_ENABLED` is true. This nanobot pin requires `mcp<2`, so the packages do not share a virtualenv, and the gateway image does not contain this one. `/usr/local/bin/id42-work` is a symlink to the console script. The directory is mode `0700` and owned by uid 1001. `python` on `PATH` in the gateway remains `/app/.venv/bin/python`.

The default factory `id42_agent.mcp_host:server` lives at `/opt/id42-agent`. It passes `session_actor` with the factory actor as the stdio fallback, so the process has one sealed identity. Listing tools return one page. `ID42_WORK_STORAGE` selects the backend. Empty or `sqlite` opens `SqliteStorage` at `/var/lib/id42-work/work.sqlite`. `postgres` opens `PostgresStorage` with `ID42_WORK_DATABASE_URL` when that variable is set, otherwise with the line in `ID42_WORK_DATABASE_URL_FILE`. It registers `echo`, `note.list`, and `note`. `note` is supervised: the side-effecting capability waits for an approval the MCP client cannot grant. `id42-work approvals` decides that approval in another process, using the same factory. `scripts/work-approve.sh` runs it inside the id42-work container. The note provider probes `operation_id` when a call is `UNCERTAIN`. An operator `applied` result is that capability payload. `notes.append` declares it as `AppendResult` (`{"appended": true, "byte_count": N}`). The command checks the value, dry-runs the executor, and leaves the call `UNCERTAIN` when either check fails. A process killed while that journal row is `IN_FLIGHT` is probed on the next resume. A process killed after the execution is stored as `VALIDATING` is finished from the `SUCCEEDED` journal and does not call the provider again. `id42-work reconcile` seals `reconcile:note` for `id42-operator` when a person has to decide. `scripts/work-reconcile.sh` runs that command. Both commands and the MCP server load one HMAC key file, `/var/lib/id42-work/authority.key` unless `ID42_WORK_AUTHORITY_KEY_PATH` names another absolute path. The factory creates that file on first use. A seal from one process verifies in the next. `scripts/work-rotate-key.sh` retires the current key. `id42_agent.mcp_stub:server` is the previous empty in-memory factory and does not use the key file. Bootstrap does not put `PYTHONPATH`, the factory, the key path, or the storage settings into `config.json`. The id42-work container reads them from its own environment. Startup writes an inline database URL or connector secret to a mode `0600` file and then unsets the inline value, so pid 1 does not keep it. A factory you supply is host code: set `ID42_WORK_FACTORY` and, when the module is not in the image, `ID42_WORK_PYTHONPATH`. Do not put that module, the SQLite file, the database URL, or the key file in the agent workspace or in the gateway container. See [id42-work.md](id42-work.md).

`enabledTools` is omitted, so it stays at the upstream default `["*"]` (`schema.py:423`), which registers tools and resources. `toolTimeout` is 120 seconds (`schema.py:422`; the upstream default is 30). A tool call returns when the runner returns, including at `WAITING_APPROVAL`.

Changing `ID42_WORK_ENABLED` after the first init does not rewrite `config.json`. Same rule as the Ollama URL and the Telegram token.

# Security

This phase is a personal agent on one machine. The defaults are tighter than upstream Compose, and they are still not a sandbox for untrusted people.

## What the container is allowed to do

| Control | Setting |
|---|---|
| Published ports | `127.0.0.1:8765` (WebUI) and `127.0.0.1:18790` (health), unless `NANOBOT_WEB_PORT` or `NANOBOT_GATEWAY_PORT` is set. The process inside the container still binds 8765 and 18790. The optional operator UI adds `127.0.0.1:8767` only while profile `id42-work-web` is up. The gateway is on `id42-store`, not the Compose default network. The operator publisher is on `id42-operator` |
| Capabilities | `cap_drop: ALL`, then `CHOWN`, `SETGID`, `SETUID` |
| Privilege gain | `no-new-privileges:true` |
| Docker socket | not mounted |
| Host home | not mounted |
| Data | named volume `nanobot-data` at `/home/nanobot/.nanobot` |
| ID42 Work store | named volume `id42-work-data` at `/var/lib/id42-work`, outside the workspace and outside any home directory. Holds the note file, the authority key, and the SQLite file |
| Postgres | optional profile `postgres`. No host port. Credentials come from `.env`. Data volume `id42-postgres-data` |
| Operator UI | optional profile `id42-work-web`. Same store and authority key. Token from `.env` or a mode `0600` file. The UI process binds `127.0.0.1:8768`. Its forwarder listens on the operator network. `id42-work-web-publish` publishes the host port on loopback |
| Process | upstream entrypoint starts as root, `chown`s the volume, then `setpriv` to uid 1000. It refuses to run the agent as root |
| CPU / memory | 1 CPU, 1 GiB limit (same order of magnitude as upstream Compose) |

`CHOWN`, `SETGID`, and `SETUID` are the capabilities upstream names for that entrypoint (`entrypoint.sh` `chown` and `setpriv --reuid=nanobot --regid=nanobot --init-groups`, and the `cap_add` list in upstream `docker-compose.yml`). No others are added. Bubblewrap's extra `SYS_ADMIN` override (`docker-compose.bwrap.yml`) is not used, because the shell tool is off.

The health handler is unauthenticated (`GET /health` in `nanobot/cli/gateway_runtime.py`). Upstream warns when it binds beyond loopback. Keep `18790` on `127.0.0.1`.

The WebUI binds `0.0.0.0` **inside** the container so Docker's port map can reach it, and the host map is loopback-only. `channels.websocket.tokenIssueSecret` is required for that wildcard bind (`WebSocketConfig.wildcard_host_requires_auth`). The password is `NANOBOT_WEB_TOKEN` in the gateway environment. A new `config.json` stores `${NANOBOT_WEB_TOKEN}`. The gateway resolves that reference at startup (`nanobot/cli/runtime_config.py`). Init does not print the password. Upstream's own Compose publishes `8765` on all host interfaces. This file does not.

The listener on 8765 is the nanobot control plane, not only chat. Without a token, the static page loads and mutation HTTP routes answer 405. `GET /webui/bootstrap` issues a short-lived token only when the request presents `tokenIssueSecret`. An authenticated WebSocket can read status and can change settings. Those settings include `tools.exec.enable`, `tools.restrictToWorkspace`, file tools, extra MCP servers, automations, skills, and channel config (`nanobot/webui/settings_runtime.py`). Remote package install stays off (`tools.webuiAllowRemotePackageInstall`, default false, written explicitly).

Governed work does not get a side door. Chat reaches `echo`, `note.list`, and `note` through the stdio factory. `note` is supervised and waits. The factory does not register an approve or reconcile tool, and it does not hand the client the note file or the connector credentials as a separate capability. Odoo and GitHub works, when their flags are on, use the same runner: autonomous reads return, supervised creates wait.

While `ID42_WORK_ENABLED` is true, or `config.json` already has `tools.mcpServers.id42-work`, the shell stays off. Startup rewrites `tools.exec.enable` and `tools.cliApps.enable` to false and logs why. A WebUI save that asks for either tool is rejected, and a process reload loads the same forced values. `NANOBOT_TOOLS__EXEC__ENABLE` and `NANOBOT_TOOLS__CLI_APPS__ENABLE` are unset before the gateway process starts. File tools also refuse the authority key, its lock file, `/var/lib/id42-work/secrets`, configured secret files, and `/proc/<pid>/environ`. They refuse writes under `/opt/id42-agent`, `/opt/id42-work`, and `/app/.venv`, which is where the lock is installed. The note log and the SQLite file stay readable by those tools when `tools.restrictToWorkspace` is off. Mode `0600` does not hide those files from uid 1000. A later change runs the id42-work server in its own container so this user cannot open the key at all.

When id42-work is off, an authenticated WebUI session can still turn `tools.exec.enable` back on. The shell then runs as uid 1000. This distribution does not fork nanobot to remove that settings route. Keep the WebUI token as carefully as a shell on the host. Containers on `id42-store` (Postgres, Ollama, the CLI, the operator UI) can also open 8765 if they have the token. A container on the Compose default network cannot. `GET /health` on 18790 stays unauthenticated and is reachable the same way: host loopback, and containers on `id42-store`.

The operator UI is separate from that WebUI. `id42-work web serve` refuses any bind that is not a loopback address, so the container runs it on `127.0.0.1:8768`. The forwarder in that container listens on its address in `id42-operator` (`10.42.76.0/24` unless `ID42_OPERATOR_SUBNET` is set) and on no other address. `id42-work-web-publish` is attached only to that network and is what Compose publishes on `127.0.0.1`. The operator network is a separate bridge, not an internal one: Docker does not publish a host port from an internal network. The application container also joins `id42-store`, so it can still reach Postgres, and it does not listen on 8767 there. Do not change the host side to `0.0.0.0`. The token is `ID42_WORK_WEB_TOKEN` or `ID42_WORK_WEB_TOKEN_FILE` on the `id42-work-web` service only. It is not passed as an argument, not written into `config.json`, and not printed. A file must be mode `0600` and must not be a symlink. Sign-in also needs actor id `id42-operator`. Pages require the session cookie and a matching origin.

## What the agent is allowed to do

Rendered on first boot, and checked by loading the file with nanobot:

- `tools.exec.enable` = `false`. The shell tool is not registered (`ExecToolConfig.enable`, default `true` upstream; `docs/configuration.md` says `false` removes it). When id42-work is enabled, startup and the process lock keep this false even if the file or the WebUI asks for the shell.
- `tools.cliApps.enable` = `false` when id42-work is enabled. `CliAppsToolConfig.enable` defaults to `true` upstream, and `run_cli_app` executes an argv. The key is omitted when id42-work is off.
- `tools.restrictToWorkspace` = `true` (default `false` in `ToolsConfig`).
- Telegram, when enabled, has an explicit `allowFrom` and not `*`.
- ID42 Work, when enabled, is one stdio MCP server. `tools.mcpServers.id42-work` has a `command` and no `url`. The image does not pass `--http`, and Compose does not publish `8766`. The default factory registers `echo`, `note.list`, and `note`. `note` calls a side-effecting capability and waits for approval. The client cannot approve or reconcile. See [id42-work.md](id42-work.md).

File tools and web tools keep their upstream defaults, with workspace restriction on for the tools that honor it. Web fetch can still reach the network. Turn web tools off in the WebUI if you do not want that (`tools.web.enable` exists upstream; this phase does not change it).

Re-enabling `tools.exec.enable` while id42-work is off gives the process a shell as uid 1000 inside the container. That user can write the data volume, including `config.json`, sessions, and memory. Do that only on purpose, and only while the id42-work server is not configured. OS-level `tools.exec.sandbox` = `bwrap` needs host user namespaces and capabilities this Compose file does not grant. An extra MCP server that runs a command is still a shell. This lock covers the built-in exec tool, the CLI-apps tool, and the file-tool paths above.

## Secrets

- `.env` is gitignored. `.env.example` has empty secrets.
- The first-boot `config.json` stores `${NANOBOT_WEB_TOKEN}` and, when Telegram is on, `${TELEGRAM_BOT_TOKEN}`. The gateway process still has those values in its environment and resolves them before use. The volume is sensitive. `docker compose down` does not delete it. `docker compose down -v` does. A WebUI settings save reloads the file and writes that copy back, so the references stay. A save of the already-resolved in-memory config would put the values on disk. Doctor warns if it finds them there.
- The ID42 Work SQLite file, the note log, and the authority key live on `id42-work-data`. The database holds execution inputs when SQLite is selected. The key file is mode `0600` and is what lets a later process trust an operator seal. It stays on that volume when Postgres is selected. `docker compose down -v` deletes that volume too. Startup, running as uid 1000, sets the store and `secrets` to mode `0700` and the key, its lock, and the secret files to mode `0600`. It does not follow a symlink. The same uid can still open those files. While id42-work is enabled, the shell is forced off and file tools cannot read those paths. The note log and the SQLite file are not in that deny list.
- Postgres is off unless you set `ID42_WORK_STORAGE=postgres` and start the `postgres` profile. The password lives in `.env` or in a mode `0600` file. A new render puts `ID42_WORK_DATABASE_URL_FILE` in the stdio child env, not the URL. When the URL is inline and no file is set, startup writes `/var/lib/id42-work/secrets/database.url` mode `0600`, owned by uid 1000. The Postgres port is not published. `docker compose down -v` also deletes `id42-postgres-data`. An older `config.json` may still contain the URL. Doctor warns and does not rewrite that file.
- Doctor, init, and the operator scripts are written so those values are not printed. A failed `getMe` reports the HTTP status, not the request URL. Key rotation prints the new key id only. A failed Postgres check does not print the database URL. The operator UI token is not printed and is not part of the gateway environment. Odoo and GitHub stay off unless their flags are true. Prefer `ODOO_API_KEY_FILE` and `ID42_WORK_GITHUB_TOKEN_FILE` (mode `0600`). A new render copies the path. An inline key or token with no file is written to `/var/lib/id42-work/secrets/` at startup and is not copied into `config.json`. Doctor warns and names the variable. The GitHub allow-list is `ID42_WORK_GITHUB_REPOSITORIES`. A repository or Odoo model outside its allow-list is rejected when the execution starts. The connector checks again when the call runs. The registered GitHub works cannot merge, close, delete, or push, and they do not comment on pull requests. Odoo has no unlink. `odoo.create` and `odoo.write` exist only when write models are set. `odoo.message.post` exists when chatter models are set, and a blank `ID42_WORK_ODOO_MESSAGE_MODELS` uses the write models. The authority key is already a path. Key bytes are not written into `config.json`.
- Do not put `.env` or the volume into a backup that other people can read. Backup tooling is out of scope here; the warning still applies.

## Ollama and Telegram

Ollama must be reachable from the container and must not listen on the public internet. See [ollama.md](ollama.md).

Telegram long polling means the host makes outbound calls to `api.telegram.org`. It does not open an inbound public port. One token must have one consumer. See [telegram.md](telegram.md).

Cloud model providers are not configured. Adding one sends conversation content to that provider.

## What this does not claim

Loopback binding protects a single-user host. It does not help if the host account is shared, if you later change the port maps to `0.0.0.0`, or if the model is instructed by untrusted text to use tools that are still enabled. There is no separate API service. Postgres is an optional profile and publishes no port. The ID42 Work server is a child process of the gateway. It does not approve work and it does not reconcile an uncertain call on behalf of the client. A person approves outside the server with `scripts/work-approve.sh`, which runs `id42-work approvals` as `id42-operator` and, on approve, resumes as `id42-agent`. The same operator id is used by `scripts/work-reconcile.sh` and by the optional operator UI. That command seals only `reconcile:note` for a decision, and `id42-agent` cannot reconcile its own call. The server and those commands share the authority key file on `id42-work-data`, so a seal from one process verifies in the other. Turning the server on registers only the three built-in works. `note` does not write until that person approves.

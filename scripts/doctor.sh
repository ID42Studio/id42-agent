#!/usr/bin/env bash
# Check the host, the rendered config, loopback ports, Ollama, and Telegram.
# Tokens are never printed. Exits non-zero when a required check fails.
set -euo pipefail

# shellcheck source=scripts/lib/common.sh
source "$(CDPATH='' cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)/lib/common.sh"

ROOT=$(id42_root)
ENV_FILE=${ID42_ENV_FILE:-$ROOT/.env}
CONFIG_PY=$ROOT/scripts/lib/config.py
COMPOSE=(docker compose --env-file "$ENV_FILE" -f "$ROOT/docker-compose.yml")
failures=0

bad() {
  echo "FAIL: $*" >&2
  failures=$((failures + 1))
}

good() {
  echo "OK: $*"
}

id42_require_cmd python3 docker

agent_version=""
if [[ -f "$ROOT/VERSION" ]]; then
  agent_version=$(tr -d '[:space:]' < "$ROOT/VERSION")
fi
if [[ "$agent_version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
  good "id42-agent ${agent_version}"
else
  bad "id42-agent version is ${agent_version:-missing}"
fi

if ! docker info >/dev/null 2>&1; then
  bad "docker daemon is not reachable"
else
  good "docker daemon is reachable ($(docker version --format '{{.Server.Version}}' 2>/dev/null || echo unknown))"
fi

if docker compose version >/dev/null 2>&1; then
  if compose_version=$(python3 "$CONFIG_PY" compose-version); then
    good "docker compose ${compose_version} supports service additional contexts"
  else
    bad "docker compose is older than 2.33.0 (service:nanobot-upstream needs 2.33.0 or newer)"
  fi
else
  bad "docker compose is not available"
fi

if docker buildx version >/dev/null 2>&1; then
  if buildx_version=$(python3 "$CONFIG_PY" buildx-version); then
    good "docker buildx ${buildx_version} meets the Compose build minimum"
  else
    bad "docker buildx is older than 0.17.0 (compose build requires buildx 0.17.0 or later; upgrade: https://github.com/docker/buildx#installing)"
  fi
else
  bad "docker buildx is not available (compose build requires buildx 0.17.0 or later; install: https://github.com/docker/buildx#installing)"
fi

if [[ ! -f "$ENV_FILE" ]]; then
  bad ".env is missing ($ENV_FILE). Copy .env.example and run make init."
  echo "id42-agent: $failures check(s) failed"
  exit 1
fi
good ".env exists"

ports_ok=0
web_port=""
gateway_port=""
if host_ports=$(python3 "$CONFIG_PY" host-ports --env-file "$ENV_FILE"); then
  web_port=${host_ports#web=}
  web_port=${web_port%% *}
  gateway_port=${host_ports##*gateway=}
  export NANOBOT_WEB_PORT="$web_port"
  export NANOBOT_GATEWAY_PORT="$gateway_port"
  ports_ok=1
  good "host ports are web ${web_port} and gateway ${gateway_port}"
else
  bad "NANOBOT_WEB_PORT or NANOBOT_GATEWAY_PORT is not a TCP port"
fi

if ! python3 "$CONFIG_PY" summary --env-file "$ENV_FILE"; then
  bad ".env could not be parsed"
fi

while IFS= read -r warning; do
  [[ -z "$warning" ]] && continue
  echo "WARN: $warning"
done < <(python3 "$CONFIG_PY" secret-warnings --env-file "$ENV_FILE")

compose_config=$(mktemp)
if ! "${COMPOSE[@]}" config --format json >"$compose_config"; then
  bad "docker compose config rejected docker-compose.yml"
  rm -f "$compose_config"
else
  good "docker compose config accepted the file"
  if [[ "$ports_ok" != "1" ]]; then
    bad "skipped compose port check because the host ports are unset"
  elif ! python3 - "$compose_config" "$web_port" "$gateway_port" <<'PY'
import json, sys
doc = json.load(open(sys.argv[1]))
web_port, gateway_port = sys.argv[2], sys.argv[3]
services = doc.get("services") or {}
gateway = services.get("nanobot-gateway") or {}
ports = gateway.get("ports") or []
# Container listeners stay 8765 and 18790. The published side is the host port.
expected = {"8765": web_port, "18790": gateway_port}
wanted = {"8765/tcp", "18790/tcp"}
seen = set()
errors = []
for item in ports:
    target = str(item.get("target") or "")
    published = str(item.get("published") or "")
    host_ip = item.get("host_ip") or ""
    key = f"{target}/tcp"
    seen.add(key)
    if host_ip not in {"127.0.0.1", "::1"}:
        errors.append(f"published port {published}->{target} is bound to {host_ip or 'all interfaces'}")
    wanted_host = expected.get(target)
    if wanted_host is not None and published != wanted_host:
        errors.append(f"container port {target} is published as {published}, expected {wanted_host}")
missing = wanted - seen
extra = seen - wanted
errors.extend(f"missing published port {name}" for name in sorted(missing))
errors.extend(f"unexpected published port {name}" for name in sorted(extra))
if errors:
    print("\n".join(errors), file=sys.stderr)
    sys.exit(1)
print(f"compose publishes host {web_port} and {gateway_port} on loopback only")
PY
  then
    bad "compose port bindings are not the configured loopback ports"
  else
    good "compose publishes host ${web_port} and ${gateway_port} on loopback only"
  fi
  rm -f "$compose_config"
fi

container_id=$("${COMPOSE[@]}" ps -q nanobot-gateway 2>/dev/null || true)
if [[ -z "$container_id" ]]; then
  bad "nanobot-gateway is not running (start it with make up)"
else
  good "nanobot-gateway container is present"
  # baseline.py exits 0 only when the baseline holds. A missing "!"
  # would report FAIL for a compliant container and hide a real violation.
  if ! python3 "$ROOT/scripts/lib/baseline.py" "$container_id"; then
    bad "running container does not match the security baseline"
  else
    good "running container binds loopback ports, drops capabilities, and has no docker socket or home mount"
  fi

  if [[ "$ports_ok" != "1" ]]; then
    bad "skipped health check because the gateway host port is unset"
  else
    health_code=$(curl --silent --show-error --output /tmp/id42-health.json --write-out "%{http_code}" --max-time 10 "http://127.0.0.1:${gateway_port}/health" || true)
  if [[ "$health_code" != "200" ]]; then
    bad "GET http://127.0.0.1:${gateway_port}/health returned ${health_code:-no response}"
  elif ! python3 - <<'PY'
import json, sys
payload = json.load(open("/tmp/id42-health.json"))
if payload.get("status") != "ok" or payload.get("ready") is not True:
    print(f"health payload is not ready: status={payload.get('status')!r} ready={payload.get('ready')!r}", file=sys.stderr)
    sys.exit(1)
PY
  then
    bad "health endpoint is up but not ready"
  else
    good "GET /health returned ready"
  fi
  fi
fi

if id42_work_run "$ENV_FILE" "$ROOT" --rm --no-deps --user 0 --entrypoint /bin/sh id42-work \
  -c 'if [ -d /var/lib/id42-work ] && [ ! -L /var/lib/id42-work ]; then chmod 700 /var/lib/id42-work 2>/dev/null || true; find /var/lib/id42-work -xdev -exec chown -h id42work:id42work {} +; fi'
then
  good "id42-work store directory is owned by the work user"
else
  bad "could not prepare the id42-work store directory"
fi

store_out=$(mktemp)
if id42_work_run "$ENV_FILE" "$ROOT" --rm --no-deps -T --user id42work \
  --entrypoint /opt/id42-work/venv/bin/python \
  -e "PYTHONPATH=/opt/id42-agent" \
  id42-work - <<'PY' | tee "$store_out"
import os
from pathlib import Path

import id42_agent.mcp_host as host

store = Path("/var/lib/id42-work")
if not store.is_dir() or not os.access(store, os.W_OK | os.X_OK):
    print("store-mount: id42-work store is not writable")
    raise SystemExit(1)
# A named volume has a different device from the container root filesystem.
if store.stat().st_dev == store.parent.stat().st_dev:
    print("store-mount: id42-work store is not a separate mount")
    raise SystemExit(1)
probe = store / ".doctor-write-probe"
probe.write_text("ok\n", encoding="utf-8")
if probe.read_text(encoding="utf-8") != "ok\n":
    print("store-mount: id42-work store write did not read back")
    raise SystemExit(1)
probe.unlink()
try:
    backend, version = host.storage_status()
except RuntimeError as exc:
    print(f"store-backend: {exc}")
    raise SystemExit(1) from None
print(f"store-ok backend={backend} schema={version}")

configured = os.environ.get("ID42_WORK_STORAGE", "").strip().lower() or "sqlite"
if configured != backend:
    print("store-backend: ID42_WORK_STORAGE does not match the opened backend")
    raise SystemExit(1)
if backend == "postgres" and "ID42_WORK_DATABASE_URL" in os.environ and os.environ.get("ID42_WORK_DATABASE_URL", "").strip():
    # A one-off doctor process may still see the inline URL. The long-running
    # server drops it after writing the file. Either form can open Postgres.
    pass
print("storage-config-ok")
PY
then
  sed -i 's/\r$//' "$store_out"
  backend=$(sed -n 's/^store-ok backend=\([^ ]*\).*/\1/p' "$store_out")
  if [[ "$backend" == "sqlite" ]]; then
    good "id42-work storage backend is sqlite"
    good "id42-work store is writable, mounted, and opens SQLite"
  elif [[ "$backend" == "postgres" ]]; then
    good "id42-work storage backend is postgres"
    good "id42-work postgres storage is reachable"
  else
    bad "id42-work store check did not report a storage backend"
  fi
  if grep -qx 'storage-config-ok' "$store_out"; then
    good "id42-work storage config matches ID42_WORK_STORAGE"
  else
    bad "id42-work storage config check did not report a result"
  fi
else
  sed -i 's/\r$//' "$store_out" || true
  if grep -q '^store-backend:' "$store_out"; then
    bad "id42-work storage backend check failed"
  else
    bad "id42-work store is not writable or not a persistent mount"
  fi
fi
rm -f "$store_out"

if [[ -n "$container_id" ]]; then
  secrets_out=$(mktemp)
  if "${COMPOSE[@]}" exec -T -u 1000 nanobot-gateway /app/.venv/bin/python - <<'PY' | tee "$secrets_out"
import os
from pathlib import Path

visible = [path for path in ("/var/lib/id42-work", "/opt/id42-work", "/usr/local/bin/id42-work") if os.path.lexists(path)]
if visible:
    print("gateway-visible=" + ",".join(visible))
    raise SystemExit(1)
print("gateway-blind")
config_path = Path("/home/nanobot/.nanobot/config.json")
if not config_path.is_file():
    print("config-secrets-absent")
    raise SystemExit(0)
text = config_path.read_text(encoding="utf-8", errors="replace")
names = []
for name in (
    "NANOBOT_WEB_TOKEN",
    "TELEGRAM_BOT_TOKEN",
    "ID42_WORK_DATABASE_URL",
    "ID42_POSTGRES_PASSWORD",
    "ODOO_API_KEY",
    "GITHUB_TOKEN",
    "ID42_WORK_WEB_TOKEN",
):
    value = os.environ.get(name, "").strip()
    if len(value) >= 8 and value in text:
        names.append(name)
document_ok = True
try:
    import json
    document = json.loads(text)
except json.JSONDecodeError:
    document_ok = False
if document_ok:
    tools = document.get("tools") if isinstance(document, dict) else None
    servers = tools.get("mcpServers") if isinstance(tools, dict) else None
    server = servers.get("id42-work") if isinstance(servers, dict) else None
    extra = server.get("env") if isinstance(server, dict) else None
    if isinstance(extra, dict) and extra:
        names.append("mcp-env")
if names:
    print("config-secrets-names=" + ",".join(names))
else:
    print("config-secrets-clean")
PY
  then
    sed -i 's/\r$//' "$secrets_out"
    if grep -qx 'gateway-blind' "$secrets_out"; then
      good "gateway cannot read the id42-work store"
    else
      bad "gateway can see the id42-work store or virtualenv"
    fi
    if grep -q '^config-secrets-names=' "$secrets_out"; then
      secret_names=$(sed -n 's/^config-secrets-names=//p' "$secrets_out")
      echo "WARN: config.json contains inline values for ${secret_names}; prefer *_FILE and render again"
    elif grep -qx 'config-secrets-clean' "$secrets_out"; then
      good "config.json does not contain inline secret values"
    fi
  else
    bad "gateway isolation check failed"
  fi
  rm -f "$secrets_out"
else
  bad "skipped the gateway isolation check because the gateway is not running"
fi

pg_container=$("${COMPOSE[@]}" --profile postgres ps -q postgres 2>/dev/null || true)
if [[ -n "$pg_container" ]]; then
  if python3 - "$pg_container" <<'PY'
import json, subprocess, sys
info = json.loads(subprocess.check_output(["docker", "inspect", sys.argv[1]], text=True))[0]
bindings = (info.get("HostConfig") or {}).get("PortBindings") or {}
published = (info.get("NetworkSettings") or {}).get("Ports") or {}
if bindings or any(value for value in published.values()):
    raise SystemExit(1)
PY
  then
    good "postgres service publishes no host port"
  else
    bad "postgres service publishes a host port"
  fi
fi

probe_out=$(mktemp)
expected_works=$(PYTHONPATH="$ROOT/docker:$ROOT/scripts/lib" python3 - "$ENV_FILE" <<'PY'
import sys
from pathlib import Path

from config import load_env_file
from id42_agent.connectors import configured_work_ids

print(",".join(configured_work_ids(load_env_file(Path(sys.argv[1])))))
PY
) || expected_works=""
if [[ -z "$expected_works" ]]; then
  bad "could not compute the configured id42-work ids"
elif id42_work_run "$ENV_FILE" "$ROOT" --rm --no-deps -T --user id42work \
  --entrypoint /app/.venv/bin/python \
  -e "ID42_EXPECTED_WORKS=${expected_works}" \
  id42-work - <"$ROOT/scripts/lib/mcp_probe.py" | tee "$probe_out"
then
  sed -i 's/\r$//' "$probe_out"
  expected_pages=$(python3 -c 'import sys; print(len([item for item in sys.argv[1].split(",") if item]))' "$expected_works")
  if grep -qx "works=${expected_works}" "$probe_out"; then
    if [[ "$expected_works" == "echo,note,note.list" ]]; then
      good "id42-work lists echo, note, and note.list"
    else
      good "id42-work lists the configured works"
    fi
  else
    bad "id42-work did not list ${expected_works}"
  fi
  if grep -qx "work_pages=${expected_pages}" "$probe_out"; then
    good "id42-work list_works is paged"
  else
    bad "id42-work list_works did not page every registered work"
  fi
  good "id42-work MCP server answered on stdio"
else
  bad "id42-work MCP server did not answer on stdio"
fi
rm -f "$probe_out"

if [[ -n "$container_id" ]]; then
  socket_out=$(mktemp)
  if "${COMPOSE[@]}" exec -T \
    -e ID42_MCP_COMMAND="/app/.venv/bin/python -m id42_agent.mcp_bridge" \
    -e "ID42_EXPECTED_WORKS=${expected_works}" \
    nanobot-gateway \
    setpriv --reuid=nanobot --regid=nanobot --init-groups \
    /app/.venv/bin/python - <"$ROOT/scripts/lib/mcp_probe.py" | tee "$socket_out"
  then
    sed -i 's/\r$//' "$socket_out"
    if grep -q "mcp-stdio-ok" "$socket_out"; then
      good "gateway reached id42-work over the socket"
    else
      bad "gateway socket probe did not complete the MCP handshake"
    fi
  else
    bad "gateway could not reach id42-work over the socket"
  fi
  rm -f "$socket_out"
else
  bad "skipped the socket probe because the gateway is not running"
fi

key_path=$(id42_authority_key_path "$ENV_FILE")
key_out=$(mktemp)
if id42_work_run "$ENV_FILE" "$ROOT" --rm --no-deps -T --user id42work \
  --entrypoint /opt/id42-work/venv/bin/python \
  -e "PYTHONPATH=/opt/id42-agent" \
  -e "ID42_WORK_AUTHORITY_KEY_PATH=${key_path}" \
  id42-work - <<'PY' | tee "$key_out"
import json
import os
import stat
from pathlib import Path

import id42_agent.mcp_host as host

path = host.authority_key_file()
parent = path.parent
if not parent.is_dir():
    raise SystemExit(f"authority key directory does not exist: {parent}")
if parent.stat().st_mode & 0o002:
    raise SystemExit("authority key directory is writable by others")
if not os.access(parent, os.W_OK | os.X_OK):
    raise SystemExit("authority key directory is not writable")

config_path = Path("/home/nanobot/.nanobot/config.json")
if config_path.is_file():
    document = json.loads(config_path.read_text(encoding="utf-8"))
    tools = document.get("tools") if isinstance(document, dict) else None
    servers = tools.get("mcpServers") if isinstance(tools, dict) else None
    server = servers.get("id42-work") if isinstance(servers, dict) else None
    if isinstance(server, dict):
        extra = server.get("env") if isinstance(server.get("env"), dict) else {}
        configured = extra.get("ID42_WORK_AUTHORITY_KEY_PATH", "")
        if not isinstance(configured, str):
            raise SystemExit("config authority key path is not a string")
        configured = configured.strip()
        expected = str(path)
        if configured and configured != expected:
            raise SystemExit(
                "config.json authority key path does not match ID42_WORK_AUTHORITY_KEY_PATH"
            )
        if not configured and expected != str(host.DEFAULT_AUTHORITY_KEY):
            raise SystemExit(
                "config.json does not pass ID42_WORK_AUTHORITY_KEY_PATH to the MCP server"
            )

if path.is_symlink():
    raise SystemExit("authority key file is a symlink")
if not path.exists():
    print("key-absent")
    raise SystemExit(0)
info = path.lstat()
if not stat.S_ISREG(info.st_mode):
    raise SystemExit("authority key file is not a regular file")
mode = stat.S_IMODE(info.st_mode)
if mode != 0o600:
    raise SystemExit(f"authority key file mode is {mode:03o}")
if info.st_uid != os.getuid():
    raise SystemExit("authority key file is not owned by the work user")
print("key-present")
PY
then
  sed -i 's/\r$//' "$key_out"
  if grep -qx 'key-present' "$key_out"; then
    good "authority key file is mode 0600 at ${key_path}; rotate it with scripts/work-rotate-key.sh"
  elif grep -qx 'key-absent' "$key_out"; then
    good "authority key file is absent and will be created mode 0600 on first use; rotate it later with scripts/work-rotate-key.sh"
  else
    bad "authority key file check failed"
  fi
else
  bad "authority key file check did not run"
fi
rm -f "$key_out"

if [[ -n "$container_id" ]]; then
  image_version=$("${COMPOSE[@]}" exec -T -u 1000 nanobot-gateway /bin/sh -c 'tr -d "[:space:]" < /opt/id42-agent/VERSION' 2>/dev/null || true)
  image_version=${image_version//$'\r'/}
  image_version=${image_version//$'\n'/}
  if [[ -z "$agent_version" || "$image_version" != "$agent_version" ]]; then
    bad "image version is ${image_version:-missing}, expected ${agent_version:-a VERSION file}"
  else
    good "image version is ${image_version}"
  fi
  image_id=$(docker inspect --format '{{.Image}}' "$container_id" 2>/dev/null || true)
  label_version=""
  if [[ -n "$image_id" ]]; then
    label_version=$(docker image inspect --format '{{ index .Config.Labels "org.opencontainers.image.version" }}' "$image_id" 2>/dev/null || true)
  fi
  label_version=${label_version//$'\r'/}
  label_version=${label_version//$'\n'/}
  if [[ -z "$agent_version" || "$label_version" != "$agent_version" ]]; then
    bad "image label org.opencontainers.image.version is ${label_version:-missing}, expected ${agent_version:-a VERSION file}"
  else
    good "image label org.opencontainers.image.version is ${label_version}"
  fi
  # Keep in sync with the Dockerfile default for ID42_WORK_REF.
  expected_pin=2db8eaf27c896b5fa9c48e90a511b82171c0cfca
  pin=$("${COMPOSE[@]}" exec -T -u id42work id42-work /bin/sh -c 'cat /opt/id42-agent/ID42_WORK_REF' 2>/dev/null || true)
  pin=${pin//$'\r'/}
  pin=${pin//$'\n'/}
  if [[ "$pin" != "$expected_pin" ]]; then
    bad "id42-work pin is ${pin:-missing}, expected $expected_pin"
  else
    good "id42-work pin is $pin"
  fi
  # Keep in sync with the Dockerfile defaults.
  expected_odoo_pin=189d96339d6d507def6c97faa6aefeb275e5f722
  expected_github_pin=5f169ae117b59e433c2f8928405f8e3c3136ca19
  odoo_pin=$("${COMPOSE[@]}" exec -T -u id42work id42-work /bin/sh -c 'cat /opt/id42-agent/ID42_WORK_ODOO_REF' 2>/dev/null || true)
  github_pin=$("${COMPOSE[@]}" exec -T -u id42work id42-work /bin/sh -c 'cat /opt/id42-agent/ID42_WORK_GITHUB_REF' 2>/dev/null || true)
  odoo_pin=${odoo_pin//$'\r'/}
  odoo_pin=${odoo_pin//$'\n'/}
  github_pin=${github_pin//$'\r'/}
  github_pin=${github_pin//$'\n'/}
  if [[ "$odoo_pin" != "$expected_odoo_pin" ]]; then
    bad "id42-work-odoo pin is ${odoo_pin:-missing}, expected $expected_odoo_pin"
  else
    good "id42-work-odoo pin is $odoo_pin"
  fi
  if [[ "$github_pin" != "$expected_github_pin" ]]; then
    bad "id42-work-github pin is ${github_pin:-missing}, expected $expected_github_pin"
  else
    good "id42-work-github pin is $github_pin"
  fi

  help_out=$(mktemp)
  if "${COMPOSE[@]}" exec -T -u id42work id42-work \
    /usr/local/bin/id42-work approvals approve --help >"$help_out" 2>&1 \
    && grep -q -- '--factory' "$help_out" \
    && grep -q -- '--actor' "$help_out" \
    && grep -q -- '--resume' "$help_out" \
    && grep -q -- '--reason' "$help_out"
  then
    good "id42-work approvals command is available"
  else
    bad "id42-work approvals command is missing or has no --factory, --actor, --reason, or --resume"
    if [[ -s "$help_out" ]]; then
      tail -n 20 "$help_out" >&2 || true
    fi
  fi
  rm -f "$help_out"

  help_out=$(mktemp)
  if "${COMPOSE[@]}" exec -T -u id42work id42-work \
    /usr/local/bin/id42-work reconcile abandon --help >"$help_out" 2>&1 \
    && grep -q -- '--factory' "$help_out" \
    && grep -q -- '--actor' "$help_out" \
    && grep -q -- '--reason' "$help_out"
  then
    good "id42-work reconcile command is available"
  else
    bad "id42-work reconcile command is missing or has no --factory, --actor, or --reason"
    if [[ -s "$help_out" ]]; then
      tail -n 20 "$help_out" >&2 || true
    fi
  fi
  rm -f "$help_out"

  help_out=$(mktemp)
  if "${COMPOSE[@]}" exec -T -u id42work id42-work \
    /usr/local/bin/id42-work web serve --help >"$help_out" 2>&1 \
    && grep -q -- '--factory' "$help_out" \
    && grep -q -- '--token-file' "$help_out" \
    && grep -q -- '--host' "$help_out"
  then
    good "id42-work web command is available"
  else
    bad "id42-work web command is missing or has no --factory, --token-file, or --host"
    if [[ -s "$help_out" ]]; then
      tail -n 20 "$help_out" >&2 || true
    fi
  fi
  rm -f "$help_out"

  web_id=$("${COMPOSE[@]}" --profile id42-work-web ps -q id42-work-web 2>/dev/null || true)
  publish_id=$("${COMPOSE[@]}" --profile id42-work-web ps -q id42-work-web-publish 2>/dev/null || true)
  if [[ -z "$web_id" && -z "$publish_id" ]]; then
    good "id42-work operator UI is not running"
  elif [[ -z "$publish_id" ]]; then
    bad "id42-work operator UI is running without the loopback publisher"
  else
    web_bind=$(docker inspect --format '{{range $p, $conf := .NetworkSettings.Ports}}{{if eq $p "8767/tcp"}}{{range $conf}}{{.HostIp}}{{end}}{{end}}{{end}}' "$publish_id")
    if [[ -n "$web_id" ]]; then
      web_published=$(docker inspect --format '{{range $p, $conf := .NetworkSettings.Ports}}{{if $conf}}published{{end}}{{end}}' "$web_id")
    else
      web_published=missing
    fi
    if [[ "$web_bind" == "127.0.0.1" && -z "$web_published" ]]; then
      good "id42-work operator UI is published on 127.0.0.1"
    else
      bad "id42-work operator UI is not published on 127.0.0.1"
    fi
  fi

  work_enabled=$(
    python3 - "$ENV_FILE" "$ROOT/scripts/lib" <<'PY'
import sys
from pathlib import Path

sys.path.insert(0, sys.argv[2])
from config import load_env_file

env = load_env_file(Path(sys.argv[1]))
print(env.get("ID42_WORK_ENABLED", "false").strip().lower() or "false")
PY
  )
  case "$work_enabled" in
    true|yes|on|1) work_enabled=true ;;
    false|no|off|0) work_enabled=false ;;
    *)
      bad "ID42_WORK_ENABLED must be true or false"
      work_enabled=""
      ;;
  esac
  if [[ -n "$work_enabled" ]]; then
    if "${COMPOSE[@]}" exec -T -u 1000 nanobot-gateway /app/.venv/bin/python - \
      assert-mcp --enabled "$work_enabled" <"$CONFIG_PY"
    then
      good "id42-work config is the socket bridge"
    else
      bad "id42-work config check failed"
    fi
  fi
  lock_out=$(mktemp)
  lock_err=$(mktemp)
  if "${COMPOSE[@]}" exec -T -u 1000 nanobot-gateway \
    /app/.venv/bin/python /opt/id42-agent/id42_agent/exec_lock.py --check \
    >"$lock_out" 2>"$lock_err"
  then
    if grep -qx "id42-exec-lock=locked" "$lock_out"; then
      good "shell tools are off while id42-work is enabled"
    elif grep -qx "id42-exec-lock=idle" "$lock_out"; then
      good "id42-work is off, so the shell-tool lock is idle"
    else
      bad "shell-tool lock check returned an unknown status"
    fi
  else
    bad "shell tools are enabled while id42-work is enabled"
    if [[ -s "$lock_err" ]]; then
      cat "$lock_err" >&2
    fi
  fi
  rm -f "$lock_out" "$lock_err"
else
  bad "skipped the id42-work config check because the gateway is not running"
fi

probe_script=$(mktemp)
cat >"$probe_script" <<'PY'
import json, sys, urllib.error, urllib.request
cfg = json.load(open("/home/nanobot/.nanobot/config.json"))
base = cfg["providers"]["ollama"]["apiBase"].rstrip("/")
model = cfg["modelPresets"]["primary"]["model"]
url = base + "/models"
try:
    with urllib.request.urlopen(url, timeout=15) as response:
        payload = json.loads(response.read().decode("utf-8"))
except Exception as exc:
    print(f"UNREACHABLE {url} {exc}", file=sys.stderr)
    sys.exit(1)
names = []
for item in payload.get("data") or []:
    if isinstance(item, dict) and isinstance(item.get("id"), str):
        names.append(item["id"])
print("MODELS " + ",".join(names))
candidates = {model, model + ":latest"}
ok = any(name in candidates or name.split(":", 1)[0] == model for name in names)
if not ok:
    print(f"MISSING {model}", file=sys.stderr)
    sys.exit(2)
print(f"MODEL_OK {model}")
PY

if [[ -n "$container_id" ]]; then
  if "${COMPOSE[@]}" exec -T -u 1000 nanobot-gateway /app/.venv/bin/python - <"$probe_script"; then
    good "Ollama is reachable from the gateway container and the configured model is listed"
  else
    bad "Ollama check from inside the gateway container failed"
  fi
else
  bad "skipped the in-container Ollama check because the gateway is not running"
fi
rm -f "$probe_script"

telegram_enabled=$(
  python3 - "$ENV_FILE" "$ROOT/scripts/lib" <<'PY'
import sys
from pathlib import Path

sys.path.insert(0, sys.argv[2])
from config import load_env_file

env = load_env_file(Path(sys.argv[1]))
print(env.get("TELEGRAM_ENABLED", "false").strip().lower())
PY
)

case "$telegram_enabled" in
  true|yes|on|1)
    if [[ -n "$container_id" ]]; then
      if "${COMPOSE[@]}" exec -T -u 1000 nanobot-gateway /app/.venv/bin/python - <<'PY'
import json, sys, urllib.error, urllib.request
cfg = json.load(open("/home/nanobot/.nanobot/config.json"))
telegram = (cfg.get("channels") or {}).get("telegram") or {}
if telegram.get("enabled") is not True:
    print("telegram is not enabled in config.json", file=sys.stderr)
    sys.exit(1)
allow = telegram.get("allowFrom") or []
if not isinstance(allow, list) or not allow or "*" in allow:
    print("channels.telegram.allowFrom is not an explicit allowlist", file=sys.stderr)
    sys.exit(1)
import os, re
raw = telegram.get("token") or ""
if not isinstance(raw, str) or not raw.strip():
    print("channels.telegram.token is empty", file=sys.stderr)
    sys.exit(1)
match = re.fullmatch(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}", raw.strip())
token = os.environ.get(match.group(1), "") if match else raw
if not token.strip():
    print("channels.telegram.token is empty", file=sys.stderr)
    sys.exit(1)
request = urllib.request.Request(f"https://api.telegram.org/bot{token}/getMe")
try:
    with urllib.request.urlopen(request, timeout=20) as response:
        payload = json.loads(response.read().decode("utf-8"))
except urllib.error.HTTPError as exc:
    print(f"Telegram getMe returned HTTP {exc.code}", file=sys.stderr)
    sys.exit(1)
except Exception as exc:
    text = str(exc).replace(token, "[redacted]")
    print(f"Telegram getMe failed: {text}", file=sys.stderr)
    sys.exit(1)
result = payload.get("result") or {}
if payload.get("ok") is not True:
    print("Telegram getMe rejected the token", file=sys.stderr)
    sys.exit(1)
print(f"telegram-bot id={result.get('id')} username={result.get('username')}")
print("telegram-allow-count=" + str(len(allow)))
PY
      then
        good "Telegram getMe succeeded and the allowlist is set"
      else
        bad "Telegram check failed"
      fi
    else
      bad "skipped in-container Telegram getMe because the gateway is not running"
    fi
    ;;
  false|no|off|0|"")
    good "Telegram is disabled; getMe was not called"
    ;;
  *)
    bad "TELEGRAM_ENABLED must be true or false"
    ;;
esac

if [[ "$failures" -ne 0 ]]; then
  echo "id42-agent: $failures check(s) failed"
  exit 1
fi

echo "id42-agent: doctor passed"

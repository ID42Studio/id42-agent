#!/usr/bin/env bash
# Shared helpers for id42-agent scripts. Source this file; do not execute it.

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  echo "id42-agent: source scripts/lib/common.sh; do not execute it" >&2
  exit 1
fi

id42_root() {
  local here
  here=$(CDPATH='' cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
  CDPATH='' cd -- "$here/../.." && pwd
}

id42_die() {
  echo "id42-agent: $*" >&2
  exit 1
}

id42_require_cmd() {
  local cmd
  for cmd in "$@"; do
    command -v "$cmd" >/dev/null 2>&1 || id42_die "required command not found: $cmd"
  done
}

id42_compose() {
  local env_file=$1
  shift
  docker compose --env-file "$env_file" "$@"
}

# Keep in sync with the images in docker-compose.yml.
ID42_GATEWAY_IMAGE=id42-agent-nanobot:0.4.2
ID42_WORK_IMAGE=id42-agent-work:0.2.0

# Refuse to continue when the gateway image has not been built.
# `docker compose run` would otherwise build it, including the
# service:nanobot-upstream additional context.
id42_require_gateway_image() {
  if ! docker info >/dev/null 2>&1; then
    return 0
  fi
  if ! docker image inspect "$ID42_GATEWAY_IMAGE" >/dev/null 2>&1; then
    id42_die "image ${ID42_GATEWAY_IMAGE} is not built. Run ./scripts/bootstrap.sh or make build first."
  fi
}

id42_require_work_image() {
  if ! docker info >/dev/null 2>&1; then
    return 0
  fi
  if ! docker image inspect "$ID42_WORK_IMAGE" >/dev/null 2>&1; then
    id42_die "image ${ID42_WORK_IMAGE} is not built. Run ./scripts/bootstrap.sh or make build first."
  fi
}

# One-off gateway container against the image that already exists.
# The overlay drops build sections so Compose does not ask BuildKit to
# resolve additional_contexts: service:nanobot-upstream on every run.
# That resolution prints provenance and "Image ... Built" and takes several
# seconds even when both images are already present. A missing image is an
# error. This does not build. The same command works when the gateway is stopped.
id42_gateway_run() {
  local env_file=$1
  local root=$2
  shift 2
  id42_require_gateway_image
  docker compose --env-file "$env_file" \
    -f "$root/docker-compose.yml" \
    -f "$root/docker/compose.nobuild.yml" \
    run --pull never "$@"
}

# Keep in sync with docker/id42_agent/mcp_host.py DEFAULT_AUTHORITY_KEY.
ID42_DEFAULT_AUTHORITY_KEY=/var/lib/id42-work/authority.key

# Print the authority key path from an env file. Empty uses the volume default.
# The path is not key material. Never print the file itself.
id42_authority_key_path() {
  local env_file=$1
  python3 - "$env_file" "$ID42_DEFAULT_AUTHORITY_KEY" <<'PY'
import sys

env_file, default = sys.argv[1], sys.argv[2]
found = ""
with open(env_file, encoding="utf-8") as handle:
    for raw in handle:
        stripped = raw.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        if key.strip() != "ID42_WORK_AUTHORITY_KEY_PATH":
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
            value = value[1:-1]
        found = value.strip()
chosen = found or default
if any(char.isspace() for char in chosen) or not chosen.startswith("/") or chosen.endswith("/"):
    sys.exit("ID42_WORK_AUTHORITY_KEY_PATH must be an absolute file path")
parts = [part for part in chosen.split("/") if part]
if not parts or ".." in parts or parts[0] in {"home", "root"}:
    sys.exit("ID42_WORK_AUTHORITY_KEY_PATH must not live under /home or /root")
print(chosen)
PY
}

# One-off id42-work container against the image that already exists.
# The overlay drops the build so Compose does not rebuild id42-agent-work.
id42_work_run() {
  local env_file=$1
  local root=$2
  shift 2
  id42_require_work_image
  docker compose --env-file "$env_file" \
    -f "$root/docker-compose.yml" \
    -f "$root/docker/compose.nobuild.yml" \
    run --pull never "$@"
}

# Prepare the store, then replace this process with a command in id42-work.
# The authority key path is passed in the environment and is not printed.
# The store may still be owned by uid 1000. Root here has CAP_DAC_OVERRIDE
# for that one-off chown, then the command runs as uid 1001.
id42_work_exec() {
  local env_file=$1
  local root=$2
  local entrypoint=$3
  shift 3
  local key_path work_pythonpath
  key_path=$(id42_authority_key_path "$env_file")
  work_pythonpath=$(python3 - "$env_file" <<'PY'
import sys
found = ""
with open(sys.argv[1], encoding="utf-8") as handle:
    for raw in handle:
        stripped = raw.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        if key.strip() != "ID42_WORK_PYTHONPATH":
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
            value = value[1:-1]
        found = value.strip()
if any(char.isspace() for char in found):
    sys.exit("ID42_WORK_PYTHONPATH cannot contain whitespace")
for part in [item for item in found.split(":") if item]:
    if not part.startswith("/") or ".." in part.split("/"):
        sys.exit("ID42_WORK_PYTHONPATH must be absolute paths")
print(found)
PY
)
  # /dev/null so a caller heredoc stays available for the exec below.
  # exec cannot run a shell function, so the second invocation is the raw command.
  id42_work_run "$env_file" "$root" --rm --no-deps --user 0 \
    --entrypoint /bin/sh id42-work \
    -c 'if [ -d /var/lib/id42-work ] && [ ! -L /var/lib/id42-work ]; then chmod 700 /var/lib/id42-work 2>/dev/null || true; find /var/lib/id42-work -xdev -exec chown -h id42work:id42work {} +; fi' \
    </dev/null
  exec docker compose --env-file "$env_file" -f "$root/docker-compose.yml" \
    -f "$root/docker/compose.nobuild.yml" \
    run --pull never --rm --no-deps -T --user id42work \
    --entrypoint "$entrypoint" \
    -e "PYTHONPATH=/opt/id42-agent${work_pythonpath:+:$work_pythonpath}" \
    -e "ID42_WORK_AUTHORITY_KEY_PATH=${key_path}" \
    id42-work "$@"
}

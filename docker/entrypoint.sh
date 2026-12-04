#!/bin/sh
# Fail closed when the data volume has no config yet.
# Upstream docker bootstrap would otherwise create a config that leaves
# tools.exec.enable on and tools.restrictToWorkspace off. id42-agent renders
# that file once, from scripts/bootstrap.sh, and does not overwrite it later.
set -eu

# The id42-work store is a named volume, not the agent workspace. Root can
# chown it (CAP_CHOWN). chmod only succeeds while root still owns the
# directory; after the first boot it is already mode 700 and owned by nanobot.
# The authority key file is created later by the factory, as uid 1000, mode
# 0600. Do not create it here. This process is root and must not write key
# material.
store=/var/lib/id42-work
if [ -d "$store" ]; then
    chmod 700 "$store" 2>/dev/null || true
    chown nanobot:nanobot "$store"
fi

dir="${HOME:-/home/nanobot}/.nanobot"
if [ ! -f "$dir/config.json" ]; then
    echo "id42-agent: $dir/config.json is missing." >&2
    echo "Run scripts/bootstrap.sh (or 'make init') before starting this container." >&2
    exit 1
fi

# Inline database and connector secrets become mode 0600 files. config.json
# already holds the paths. This does not write the authority key. The module
# switches to uid 1000: this process has no DAC_OVERRIDE, so it cannot search
# the mode 0700 store after the chown above.
if ! /app/.venv/bin/python -m id42_agent.materialize; then
    echo "id42-agent: could not store inline secrets as files." >&2
    exit 1
fi

# The id42-work server shares uid 1000 with the gateway. Force the shell and
# the CLI-apps runner off when that server is configured, then drop the
# nanobot env vars that would turn them back on. A later os.execv restart
# inherits the cleaned environment. The .pth hook enforces the same rule
# when this script does not run again.
lock_status=$(/app/.venv/bin/python /opt/id42-agent/id42_agent/exec_lock.py --apply) || exit 1
case "$lock_status" in
    active)
        if [ -n "${NANOBOT_TOOLS__EXEC__ENABLE:-}${NANOBOT_TOOLS__CLI_APPS__ENABLE:-}" ]; then
            echo "id42-agent: ignoring NANOBOT_TOOLS__EXEC__ENABLE and NANOBOT_TOOLS__CLI_APPS__ENABLE because id42-work is enabled." >&2
        fi
        unset NANOBOT_TOOLS__EXEC__ENABLE
        unset NANOBOT_TOOLS__CLI_APPS__ENABLE
        ;;
    inactive) ;;
    *)
        echo "id42-agent: unexpected shell lock status." >&2
        exit 1
        ;;
esac

exec /usr/local/bin/entrypoint.sh "$@"

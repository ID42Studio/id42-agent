#!/bin/sh
# Fail closed when the data volume has no config yet.
# Upstream docker bootstrap would otherwise create a config that leaves
# tools.exec.enable on and tools.restrictToWorkspace off. id42-agent renders
# that file once, from scripts/bootstrap.sh, and does not overwrite it later.
#
# This container does not mount the id42-work store. The authority key, the
# secret files, and the database stay in the id42-work container. An old
# stdio MCP block is rewritten to the socket bridge. The shell lock stays
# on as defense in depth: a shell here can still read the session and speak
# MCP.
set -eu

dir="${HOME:-/home/nanobot}/.nanobot"
if [ ! -f "$dir/config.json" ]; then
    echo "id42-agent: $dir/config.json is missing." >&2
    echo "Run scripts/bootstrap.sh (or 'make init') before starting this container." >&2
    exit 1
fi

# config.json is mode 0600 and owned by uid 1000. This process is root and
# has no CAP_DAC_OVERRIDE, so the module switches to uid 1000 before reading
# the file. A missing id42-work server is left missing.
transport_status=$(/app/.venv/bin/python -m id42_agent.mcp_transport --apply) || exit 1
case "$transport_status" in
    rewritten|unchanged|absent) ;;
    *)
        echo "id42-agent: unexpected MCP transport status." >&2
        exit 1
        ;;
esac

# Force the shell and the CLI-apps runner off when id42-work is configured,
# then drop the nanobot env vars that would turn them back on. A later
# os.execv restart inherits the cleaned environment. The .pth hook enforces
# the same rule when this script does not run again.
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

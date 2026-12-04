#!/bin/sh
# Start the id42-work server as uid 1001.
# The data volume may still be owned by uid 1000 from an older install.
# This process is root and has CAP_DAC_OVERRIDE and CAP_DAC_READ_SEARCH
# only so it can walk that tree and hand it to id42work. The server
# itself starts with an empty capability set.
# Inline secrets are written to mode 0600 files and then removed from
# the environment so pid 1 does not keep them. The operator UI token is
# not handled here.
set -eu

store=/var/lib/id42-work
sock=/run/id42-mcp

if [ -d "$store" ] && [ ! -L "$store" ]; then
    # chmod needs ownership. A volume already owned by uid 1000 keeps
    # its mode; chown below still runs, and CAP_CHOWN does not need
    # CAP_FOWNER.
    chmod 700 "$store" 2>/dev/null || true
    find "$store" -xdev -exec chown -h id42work:id42work {} +
fi

if [ -d "$sock" ] && [ ! -L "$sock" ]; then
    # chmod while this process still owns the mount. chown keeps the mode.
    chmod 2750 "$sock" 2>/dev/null || true
    chown id42work:id42mcp "$sock"
fi

export PYTHONPATH="/opt/id42-agent${PYTHONPATH:+:$PYTHONPATH}"
if ! /opt/id42-work/venv/bin/python -m id42_agent.materialize; then
    echo "id42-agent: could not store inline secrets as files." >&2
    exit 1
fi

# The file path is not a secret. The value must not stay in pid 1.
if [ -n "${ID42_WORK_DATABASE_URL:-}" ]; then
    if [ -z "${ID42_WORK_DATABASE_URL_FILE:-}" ]; then
        export ID42_WORK_DATABASE_URL_FILE=/var/lib/id42-work/secrets/database.url
    fi
    unset ID42_WORK_DATABASE_URL
fi
if [ -n "${ODOO_API_KEY:-}" ]; then
    if [ -z "${ODOO_API_KEY_FILE:-}" ]; then
        export ODOO_API_KEY_FILE=/var/lib/id42-work/secrets/odoo.key
    fi
    unset ODOO_API_KEY
fi
if [ -n "${GITHUB_TOKEN:-}" ]; then
    if [ -z "${ID42_WORK_GITHUB_TOKEN_FILE:-}" ]; then
        export ID42_WORK_GITHUB_TOKEN_FILE=/var/lib/id42-work/secrets/github.token
    fi
    unset GITHUB_TOKEN
fi

exec setpriv \
    --reuid=id42work \
    --regid=id42work \
    --init-groups \
    --inh-caps=-all \
    --ambient-caps=-all \
    --bounding-set=-all \
    "$@"

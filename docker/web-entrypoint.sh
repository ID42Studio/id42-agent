#!/bin/sh
# Start the id42-work operator UI as uid 1001.
# The UI binds 127.0.0.1. docker/id42_agent/web_front.py forwards the
# published port to that listener. The token is an environment variable
# or a mode 0600 file. It is not a process argument and is not printed.
# The token stays in this process. Database and connector secrets are
# moved to files and removed from the environment.
set -eu

store=/var/lib/id42-work
if [ -d "$store" ] && [ ! -L "$store" ]; then
    chmod 700 "$store" 2>/dev/null || true
    find "$store" -xdev -exec chown -h id42work:id42work {} +
fi

if [ -z "${ID42_WORK_WEB_TOKEN:-}" ] && [ -z "${ID42_WORK_WEB_TOKEN_FILE:-}" ]; then
    echo "id42-agent: set ID42_WORK_WEB_TOKEN or ID42_WORK_WEB_TOKEN_FILE before starting the operator UI." >&2
    exit 1
fi
# An empty file path would override the token. Drop blank values.
if [ -z "${ID42_WORK_WEB_TOKEN_FILE:-}" ]; then
    unset ID42_WORK_WEB_TOKEN_FILE
fi
if [ -z "${ID42_WORK_WEB_TOKEN:-}" ]; then
    unset ID42_WORK_WEB_TOKEN
fi

export PYTHONPATH="/opt/id42-agent${PYTHONPATH:+:$PYTHONPATH}"
if ! /opt/id42-work/venv/bin/python -m id42_agent.materialize; then
    echo "id42-agent: could not store inline secrets as files." >&2
    exit 1
fi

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
    /opt/id42-work/venv/bin/python -m id42_agent.web_front

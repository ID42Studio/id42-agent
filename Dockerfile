# The image named "upstream" is the pinned nanobot Dockerfile, passed by
# Compose as an additional build context (service:nanobot-upstream).
# This image is the gateway. It does not contain the id42-work virtualenv.
# That virtualenv is installed by Dockerfile.work into id42-agent-work,
# which is the only image that can read the authority key and the data volume.
FROM upstream

USER root

COPY docker/id42_agent /opt/id42-agent/id42_agent

ENV PYTHONPATH=/opt/id42-agent

# id42-agent release. Keep this, the VERSION file, and the Compose label
# org.opencontainers.image.version on the same string.
ARG ID42_AGENT_VERSION=0.2.0
COPY VERSION /opt/id42-agent/VERSION

# uid 1000 is nanobot, from the upstream image. uid 1001 is the id42-work
# server. gid 1002 is the MCP socket group. Both users are members, so the
# gateway can connect and cannot replace the socket inode.
RUN set -eu; \
    got=$(tr -d '[:space:]' < /opt/id42-agent/VERSION); \
    if [ "$got" != "$ID42_AGENT_VERSION" ]; then \
      echo "id42-agent: VERSION is ${got:-missing}, expected ${ID42_AGENT_VERSION}" >&2; \
      exit 1; \
    fi; \
    groupadd --gid 1001 id42work; \
    groupadd --gid 1002 id42mcp; \
    useradd --uid 1001 --gid 1001 --no-create-home --shell /usr/sbin/nologin id42work; \
    usermod -aG id42mcp id42work; \
    usermod -aG id42mcp nanobot; \
    rm -f /opt/id42-agent/id42_agent/build_check.py \
      /opt/id42-agent/id42_agent/__pycache__/build_check*.pyc; \
    chown -R root:root /opt/id42-agent; \
    chmod -R a+rX,a-w /opt/id42-agent

# The gateway restart uses os.execv without -S, so site-packages .pth files
# still run. This one installs the shell lock in the nanobot interpreter only.
# The file sorts after other .pth names. uid 1000 owns the directory and must
# not be given a shell that can replace the file; file tools are denied this
# tree while id42-work is on.
RUN /app/.venv/bin/python - <<'PY'
import os
import pathlib
import site
import subprocess

roots = [pathlib.Path(item) for item in site.getsitepackages()]
if not roots:
    raise SystemExit("id42-agent: nanobot site-packages is missing")
target = roots[0] / "~id42-exec-lock.pth"
target.write_text("/opt/id42-agent\nimport id42_agent.exec_lock\n", encoding="utf-8")
os.chmod(target, 0o644)
subprocess.check_call(
    ["/app/.venv/bin/python", "-c", "import id42_agent.exec_lock"],
)
PY

LABEL org.opencontainers.image.version="${ID42_AGENT_VERSION}"

USER root

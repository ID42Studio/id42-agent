"""Security baseline for the running nanobot-gateway container.

A compliant container publishes the WebUI and health ports on loopback.
The container ports stay 8765 and 18790. The host ports are
NANOBOT_WEB_PORT and NANOBOT_GATEWAY_PORT, or those same numbers when the
variables are unset. It drops every
capability except CHOWN, SETGID, and SETUID, sets no-new-privileges, and
does not mount the Docker socket or a host home directory. The read-only
entrypoint script is the one allowed bind from a checkout, including when
that checkout lives under /home (GitHub runners and typical developer clones).

Named volumes are not host home directories. nanobot-data is mounted at
/home/nanobot/.nanobot. The id42-work store is not mounted in this
container. The MCP socket volume is mounted at /run/id42-mcp.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Mapping

ENTRYPOINT_DEST = "/id42/entrypoint.sh"
ENTRYPOINT_SUFFIX = "/docker/entrypoint.sh"
ALLOWED_CAPS = frozenset({"CHOWN", "SETGID", "SETUID"})
LOOPBACK = frozenset({"127.0.0.1", "::1"})
# Container listeners. The host side comes from NANOBOT_WEB_PORT and
# NANOBOT_GATEWAY_PORT. config.json inside the container keeps 8765 and 18790.
PUBLISHED = (
    ("8765/tcp", "NANOBOT_WEB_PORT", "8765"),
    ("18790/tcp", "NANOBOT_GATEWAY_PORT", "18790"),
)


def _caps(items) -> set[str]:
    names = set()
    for item in items or []:
        name = str(item).upper()
        if name.startswith("CAP_"):
            name = name[4:]
        names.add(name)
    return names


def _host_home(source: str) -> bool:
    if source == "/root" or source.startswith("/root/"):
        return True
    parts = source.split("/")
    return len(parts) >= 3 and parts[1] == "home" and bool(parts[2])


def mount_errors(source: str, destination: str) -> list[str]:
    errors = []
    blob = f"{source} {destination}"
    if "docker.sock" in blob:
        errors.append("docker socket is mounted")
    if destination in {"/home", "/root", "/home/nanobot"}:
        errors.append(f"home directory is mounted ({source} -> {destination})")
        return errors
    # The store stays in the id42-work container. A mount here would put
    # the authority key on the gateway filesystem.
    if destination == "/var/lib/id42-work" or destination.startswith("/var/lib/id42-work/"):
        errors.append("id42-work store is mounted in the gateway")
    # Named volumes are mounted inside the container. Their source is a
    # Docker volume path, not a host home: nanobot-data at
    # /home/nanobot/.nanobot. Reject a bind of the host home (or anything
    # under it) except the single read-only entrypoint script.
    if _host_home(source):
        allowed = (
            destination == ENTRYPOINT_DEST and source.endswith(ENTRYPOINT_SUFFIX)
        )
        if not allowed:
            errors.append(f"home directory is mounted ({source} -> {destination})")
    return errors


def _expected_host_port(name: str, default: str, environ: Mapping[str, str]) -> str:
    raw = environ.get(name, "").strip()
    if not raw:
        return default
    if raw.isdigit() and 1 <= int(raw) <= 65535:
        return raw
    return ""


def security_errors(info: dict, *, environ: Mapping[str, str] | None = None) -> list[str]:
    host = info["HostConfig"]
    errors: list[str] = []
    env = os.environ if environ is None else environ
    bindings = host.get("PortBindings") or {}
    for port, name, default in PUBLISHED:
        expected = _expected_host_port(name, default, env)
        if not expected:
            errors.append(f"{name} is not a TCP port from 1 to 65535")
            continue
        items = bindings.get(port) or []
        if not items:
            errors.append(f"{port} is not published")
            continue
        for item in items:
            ip = item.get("HostIp") or ""
            if ip not in LOOPBACK:
                errors.append(f"{port} is published on {ip or 'all interfaces'}")
            host_port = str(item.get("HostPort") or "")
            if host_port != expected:
                errors.append(
                    f"{port} is published on host port {host_port or 'unset'}, expected {expected}"
                )
    destinations = set()
    for mount in info.get("Mounts") or []:
        destination = mount.get("Destination") or ""
        destinations.add(destination)
        errors.extend(mount_errors(mount.get("Source") or "", destination))
    if "/run/id42-mcp" not in destinations:
        errors.append("MCP socket volume is not mounted")
    dropped = _caps(host.get("CapDrop"))
    added = _caps(host.get("CapAdd"))
    if "ALL" not in dropped:
        errors.append(f"cap_drop is {sorted(dropped)}")
    extra = added - ALLOWED_CAPS
    if extra:
        errors.append(f"unexpected capabilities: {sorted(extra)}")
    security = " ".join(host.get("SecurityOpt") or [])
    if "no-new-privileges" not in security:
        errors.append("no-new-privileges is not set")
    return errors


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: baseline.py CONTAINER", file=sys.stderr)
        return 2
    raw = subprocess.check_output(["docker", "inspect", argv[1]], text=True)
    errors = security_errors(json.loads(raw)[0])
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))

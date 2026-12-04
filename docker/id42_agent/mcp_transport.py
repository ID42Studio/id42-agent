"""Point an existing id42-work MCP block at the socket bridge.

The gateway entrypoint runs this before the shell lock. A config that
still names the old stdio command is rewritten. A missing server is left
missing: ``ID42_WORK_ENABLED`` is not turned back on from here. The
factory, the storage settings, and the secret paths are not written into
``config.json``. They stay in the id42-work container.

This module does not import ``id42_agent.exec_lock``. Importing that
module installs the shell-lock hook.
"""

from __future__ import annotations

import argparse
import errno
import json
import os
import pwd
import sys
import tempfile
from pathlib import Path
from typing import Any

from id42_agent.mcp_bridge import ARGS, COMMAND

DEFAULT_CONFIG = Path("/home/nanobot/.nanobot/config.json")
_TIMEOUT = 120


def _log(message: str) -> None:
    print(f"id42-agent: {message}", file=sys.stderr)


def _become_nanobot() -> None:
    """Drop to uid 1000 before reading mode 0600 config. Root has no DAC_OVERRIDE."""
    if os.geteuid() != 0:
        return
    try:
        user = pwd.getpwnam("nanobot")
    except KeyError:
        raise SystemExit("id42-agent: user nanobot is missing") from None
    try:
        os.initgroups(user.pw_name, user.pw_gid)
        os.setgid(user.pw_gid)
        os.setuid(user.pw_uid)
    except OSError as exc:
        raise SystemExit(f"id42-agent: cannot switch to nanobot: {exc.strerror}") from None


def _timeout(server: dict[str, Any]) -> int:
    value = server.get("toolTimeout", _TIMEOUT)
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        return _TIMEOUT
    return value


def bridge_server(timeout: int = _TIMEOUT) -> dict[str, Any]:
    return {"command": COMMAND, "args": list(ARGS), "toolTimeout": timeout}


def is_bridge(server: object) -> bool:
    if not isinstance(server, dict):
        return False
    if server.get("command") != COMMAND or server.get("args") != list(ARGS):
        return False
    if server.get("type") not in (None, "stdio"):
        return False
    url = server.get("url")
    if isinstance(url, str) and url.strip():
        return False
    if url not in (None, ""):
        return False
    env = server.get("env")
    if isinstance(env, dict) and env:
        return False
    if env not in (None, {}):
        return False
    for name in ("headers", "header"):
        if server.get(name):
            return False
    return True


def rewrite_document(document: dict[str, Any]) -> str:
    """Return ``rewritten``, ``unchanged``, or ``absent``."""
    tools = document.get("tools")
    if not isinstance(tools, dict):
        return "absent"
    servers = tools.get("mcpServers")
    if servers is None:
        servers = tools.get("mcp_servers")
    if not isinstance(servers, dict) or "id42-work" not in servers:
        return "absent"
    current = servers["id42-work"]
    if is_bridge(current):
        return "unchanged"
    timeout = _timeout(current) if isinstance(current, dict) else _TIMEOUT
    servers["id42-work"] = bridge_server(timeout)
    return "rewritten"


def _read(path: Path) -> dict[str, Any]:
    if path.is_symlink():
        raise OSError(errno.ELOOP, "config.json is a symlink", str(path))
    flags = os.O_RDONLY | os.O_CLOEXEC
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    descriptor = os.open(path, flags)
    with os.fdopen(descriptor, "r", encoding="utf-8") as handle:
        document = json.loads(handle.read())
    if not isinstance(document, dict):
        raise OSError(errno.EINVAL, "config.json must be a JSON object", str(path))
    return document


def _write(path: Path, document: dict[str, Any]) -> None:
    payload = (json.dumps(document, indent=2) + "\n").encode("utf-8")
    directory = path.parent
    descriptor, temp_name = tempfile.mkstemp(prefix=".config.", dir=directory)
    try:
        os.write(descriptor, payload)
        os.fchmod(descriptor, 0o600)
    finally:
        os.close(descriptor)
    os.replace(temp_name, path)
    os.chmod(path, 0o600)


def apply_config(path: Path) -> str:
    document = _read(path)
    status = rewrite_document(document)
    if status == "rewritten":
        _write(path, document)
        _log("rewrote tools.mcpServers.id42-work to the socket bridge")
    return status


def _self_test() -> None:
    import tempfile as _tempfile

    with _tempfile.TemporaryDirectory() as raw:
        root = Path(raw)
        config = root / "config.json"
        old = {
            "tools": {
                "mcpServers": {
                    "id42-work": {
                        "command": "id42-work",
                        "args": ["mcp", "serve", "--factory", "id42_agent.mcp_host:server", "--http"],
                        "toolTimeout": 45,
                        "env": {
                            "PYTHONPATH": "/opt/id42-agent",
                            "ID42_WORK_DATABASE_URL_FILE": "/var/lib/id42-work/secrets/database.url",
                        },
                        "url": "http://127.0.0.1:8766/mcp",
                    }
                }
            }
        }
        config.write_text(json.dumps(old), encoding="utf-8")
        status = apply_config(config)
        if status != "rewritten":
            raise SystemExit("old stdio block was not rewritten")
        rewritten = json.loads(config.read_text(encoding="utf-8"))
        server = rewritten["tools"]["mcpServers"]["id42-work"]
        if server != bridge_server(45):
            raise SystemExit(f"bridge shape is {server!r}")
        if "database.url" in config.read_text(encoding="utf-8"):
            raise SystemExit("secret path survived the rewrite")
        again = apply_config(config)
        if again != "unchanged":
            raise SystemExit("a bridge block was rewritten again")
        bare = root / "bare.json"
        bare.write_text(json.dumps({"tools": {"exec": {"enable": False}}}), encoding="utf-8")
        if apply_config(bare) != "absent":
            raise SystemExit("a missing server was invented")
        if "mcpServers" in json.loads(bare.read_text(encoding="utf-8")).get("tools", {}):
            raise SystemExit("a missing server was added")
        bad_timeout = {
            "tools": {
                "mcpServers": {
                    "id42-work": {"command": "id42-work", "toolTimeout": True},
                }
            }
        }
        timed = root / "timed.json"
        timed.write_text(json.dumps(bad_timeout), encoding="utf-8")
        if apply_config(timed) != "rewritten":
            raise SystemExit("a bad timeout was left in place")
        if json.loads(timed.read_text(encoding="utf-8"))["tools"]["mcpServers"]["id42-work"]["toolTimeout"] != _TIMEOUT:
            raise SystemExit("a bad timeout was not replaced")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Rewrite the id42-work MCP block to the socket bridge.")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--config", default=str(DEFAULT_CONFIG))
    args = parser.parse_args(argv)
    if args.self_test == args.apply:
        parser.error("choose one of --apply or --self-test")
    if args.self_test:
        _self_test()
        print("mcp-transport-self-test-ok")
        return 0
    if os.geteuid() == 0:
        _become_nanobot()
    try:
        print(apply_config(Path(args.config)))
    except OSError as exc:
        _log(exc.strerror or str(exc))
        return 1
    except json.JSONDecodeError:
        _log("config.json is not valid JSON")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

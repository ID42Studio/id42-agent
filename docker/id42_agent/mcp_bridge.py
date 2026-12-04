"""Copy one stdio MCP session onto the id42-work socket.

nanobot starts this module as the ``id42-work`` MCP command. It runs no
shell and does not import the factory. The socket is the only path from
the gateway container to the id42-work container.
"""

from __future__ import annotations

import os
import selectors
import socket
import sys
import time
from pathlib import Path

SOCKET = Path("/run/id42-mcp/mcp.sock")
COMMAND = "/app/.venv/bin/python"
ARGS = ["-m", "id42_agent.mcp_bridge"]
_WAIT_S = 30.0


def _connect() -> socket.socket:
    deadline = time.monotonic() + _WAIT_S
    last = "unavailable"
    while True:
        client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            client.connect(str(SOCKET))
        except OSError as exc:
            client.close()
            last = exc.strerror or "unavailable"
            if time.monotonic() >= deadline:
                print(f"id42-agent: MCP socket is not available: {last}", file=sys.stderr)
                raise SystemExit(1) from None
            time.sleep(0.2)
            continue
        return client


def _copy(client: socket.socket) -> None:
    """Move bytes between stdio and the socket until either side closes."""
    client.setblocking(False)
    os.set_blocking(sys.stdin.fileno(), False)
    os.set_blocking(sys.stdout.fileno(), False)
    selector = selectors.DefaultSelector()
    selector.register(sys.stdin.fileno(), selectors.EVENT_READ, "stdin")
    selector.register(client, selectors.EVENT_READ, "socket")
    stdin_open = True
    socket_open = True
    while socket_open:
        events = selector.select(timeout=1.0)
        if not events:
            continue
        for key, _mask in events:
            if key.data == "stdin":
                chunk = os.read(sys.stdin.fileno(), 65536)
                if not chunk:
                    selector.unregister(sys.stdin.fileno())
                    stdin_open = False
                    try:
                        client.shutdown(socket.SHUT_WR)
                    except OSError:
                        pass
                    continue
                client.setblocking(True)
                try:
                    client.sendall(chunk)
                finally:
                    client.setblocking(False)
            else:
                try:
                    chunk = client.recv(65536)
                except OSError:
                    chunk = b""
                if not chunk:
                    selector.unregister(client)
                    socket_open = False
                    continue
                os.write(sys.stdout.fileno(), chunk)


def main() -> None:
    client = _connect()
    try:
        _copy(client)
    finally:
        client.close()


if __name__ == "__main__":
    main()

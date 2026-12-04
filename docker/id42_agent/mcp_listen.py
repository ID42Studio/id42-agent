"""Accept MCP sessions on a Unix socket and serve each one over stdio.

The process is pid 1 of the id42-work container. Each accepted peer is
checked with ``SO_PEERCRED``. A matching peer gets one
``id42-work mcp serve`` child. The child inherits this process's
environment, including the factory, the storage backend, and the secret
file paths. The gateway reaches only the socket.
"""

from __future__ import annotations

import os
import re
import signal
import socket
import stat
import struct
import subprocess
import sys
import threading
from pathlib import Path

SOCKET_DIR = Path("/run/id42-mcp")
SOCKET_PATH = SOCKET_DIR / "mcp.sock"
# Gateway uid 1000, and this container's uid 1001 (healthcheck and local probes).
ALLOWED_UIDS = frozenset({1000, 1001})
_DEFAULT_FACTORY = "id42_agent.mcp_host:server"
_FACTORY_RE = re.compile(r"\A[A-Za-z_][\w.]*:[A-Za-z_]\w*\Z")
_IMAGE_PYTHONPATH = "/opt/id42-agent"
_CHILD = "/usr/local/bin/id42-work"
_stop = False


def _factory() -> str:
    raw = os.environ.get("ID42_WORK_FACTORY", "").strip() or _DEFAULT_FACTORY
    if _FACTORY_RE.fullmatch(raw) is None:
        print("id42-agent: ID42_WORK_FACTORY is not module:callable", file=sys.stderr)
        raise SystemExit(1)
    return raw


def _pythonpath() -> str:
    extra = os.environ.get("ID42_WORK_PYTHONPATH", "").strip()
    if not extra:
        return _IMAGE_PYTHONPATH
    parts = []
    for part in extra.split(":"):
        if not part.startswith("/") or ".." in part.split("/"):
            print("id42-agent: ID42_WORK_PYTHONPATH must be absolute paths", file=sys.stderr)
            raise SystemExit(1)
        parts.append(part)
    return _IMAGE_PYTHONPATH + ":" + ":".join(parts)


def _peer_uid(connection: socket.socket) -> int | None:
    try:
        raw = connection.getsockopt(
            socket.SOL_SOCKET,
            socket.SO_PEERCRED,
            struct.calcsize("3i"),
        )
    except (AttributeError, OSError):
        return None
    _pid, uid, _gid = struct.unpack("3i", raw)
    return uid


def _write_all(stream, chunk: bytes) -> None:
    view = memoryview(chunk)
    while view:
        written = stream.write(view)
        if not written:
            raise OSError("id42-work stdin accepted no bytes")
        view = view[written:]


def _pump(source, dest_write, on_done) -> None:
    try:
        while True:
            chunk = source(65536)
            if not chunk:
                break
            dest_write(chunk)
    except OSError:
        pass
    finally:
        on_done()


def _serve(connection: socket.socket, factory: str, child_env: dict[str, str]) -> None:
    uid = _peer_uid(connection)
    if uid not in ALLOWED_UIDS:
        print(f"id42-agent: refused MCP peer uid {uid}", file=sys.stderr)
        connection.close()
        return
    connection.settimeout(5.0)
    try:
        first = connection.recv(65536)
    except (TimeoutError, OSError):
        connection.close()
        return
    if not first:
        connection.close()
        return
    connection.settimeout(None)
    process = subprocess.Popen(  # noqa: S603 - fixed argv, factory already checked
        [_CHILD, "mcp", "serve", "--factory", factory],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=None,
        env=child_env,
        close_fds=True,
        # Unbuffered. A buffered stdout.read(65536) waits for 64 KiB or EOF,
        # so a one-line MCP response never reaches the gateway.
        bufsize=0,
    )
    assert process.stdin is not None
    assert process.stdout is not None
    try:
        _write_all(process.stdin, first)
    except OSError:
        process.kill()
        connection.close()
        return

    def _close_stdin() -> None:
        try:
            process.stdin.close()
        except OSError:
            pass

    def _shutdown_socket() -> None:
        try:
            connection.shutdown(socket.SHUT_WR)
        except OSError:
            pass

    def _write_stdin(chunk: bytes) -> None:
        _write_all(process.stdin, chunk)

    left = threading.Thread(
        target=_pump,
        args=(connection.recv, _write_stdin, _close_stdin),
        daemon=True,
    )
    right = threading.Thread(
        target=_pump,
        args=(process.stdout.read, connection.sendall, _shutdown_socket),
        daemon=True,
    )
    left.start()
    right.start()
    process.wait()
    left.join(timeout=1)
    right.join(timeout=1)
    if process.poll() is None:
        process.kill()
    connection.close()


def _unlink() -> None:
    try:
        if SOCKET_PATH.is_socket():
            SOCKET_PATH.unlink()
    except OSError:
        pass


def _handle_stop(_signum: int, _frame: object) -> None:
    global _stop
    _stop = True
    _unlink()


def _listen() -> socket.socket:
    if SOCKET_DIR.is_symlink() or not SOCKET_DIR.is_dir():
        print("id42-agent: MCP socket directory is missing", file=sys.stderr)
        raise SystemExit(1)
    if SOCKET_PATH.is_symlink() or (SOCKET_PATH.exists() and not SOCKET_PATH.is_socket()):
        print("id42-agent: MCP socket path is not a socket", file=sys.stderr)
        raise SystemExit(1)
    _unlink()
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    # Group id42mcp can connect. Other users cannot replace the inode:
    # the directory is setgid and not group-writable.
    os.umask(0o117)
    server.bind(str(SOCKET_PATH))
    os.chmod(SOCKET_PATH, 0o660)
    mode = stat.S_IMODE(SOCKET_PATH.stat().st_mode)
    if mode != 0o660:
        print("id42-agent: MCP socket mode is not 0660", file=sys.stderr)
        raise SystemExit(1)
    server.listen(16)
    server.settimeout(1.0)
    return server


def main() -> None:
    factory = _factory()
    child_env = os.environ.copy()
    child_env["PYTHONPATH"] = _pythonpath()
    signal.signal(signal.SIGTERM, _handle_stop)
    signal.signal(signal.SIGINT, _handle_stop)
    server = _listen()
    try:
        while not _stop:
            try:
                connection, _address = server.accept()
            except TimeoutError:
                continue
            except OSError:
                break
            threading.Thread(
                target=_serve,
                args=(connection, factory, child_env),
                daemon=True,
            ).start()
    finally:
        server.close()
        _unlink()


if __name__ == "__main__":
    main()

"""Keep the nanobot shell off while id42-work is configured.

The id42-work server runs in another container as uid 1001. The authority
key is not mounted here. The lock stays anyway. A shell in this container
can read the session and speak MCP through the socket bridge, and file
tools must not rewrite this hook. This module is imported from a
site-packages ``.pth`` in the nanobot interpreter, including after
``os.execv`` restarts that skip ``docker/entrypoint.sh``.

The id42-work interpreter does not load that ``.pth``.
"""

from __future__ import annotations

import argparse
import errno
import json
import os
import pwd
import re
import stat
import sys
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

DEFAULT_CONFIG = Path("/home/nanobot/.nanobot/config.json")
DEFAULT_STORE = Path("/var/lib/id42-work")
DEFAULT_KEY = DEFAULT_STORE / "authority.key"
DEFAULT_SECRETS = DEFAULT_STORE / "secrets"

# Process-wide so a ``.pth`` import and ``python -m`` share one lock.
# Setting this variable turns the lock on. It cannot turn the lock off.
_ENGAGED = "ID42_EXEC_LOCK_ENGAGED"
_ANNOUNCED = "ID42_EXEC_LOCK_ANNOUNCED"

_TRUE = {"1", "true", "yes", "on"}
_SHELL_ENV = (
    "NANOBOT_TOOLS__EXEC__ENABLE",
    "NANOBOT_TOOLS__CLI_APPS__ENABLE",
)
_SECRET_ENV = (
    "ID42_WORK_AUTHORITY_KEY_PATH",
    "ID42_WORK_DATABASE_URL_FILE",
    "ODOO_API_KEY_FILE",
    "ID42_WORK_GITHUB_TOKEN_FILE",
)
_SHELL_VALUE_KEYS = (
    "tools.exec.enable",
    "tools.cli_apps.enable",
    "tools.cliApps.enable",
)
_BLOCKED_TOOL_NAMES = frozenset({"exec", "run_cli_app", "rg"})
_BLOCKED_CONFIG_KEYS = frozenset({"exec", "cli_apps"})
_WRITE_ROOTS = (
    Path("/opt/id42-agent"),
    Path("/opt/id42-work"),
    Path("/app/.venv"),
    Path("/usr/local/bin/entrypoint.sh"),
    Path("/id42/entrypoint.sh"),
    Path("/usr/local/bin/id42-work"),
)
_PROC_SENSITIVE = re.compile(r"^/proc/(?:self|\d+)/(?:environ|mem|fd)(?:/|$)")
_TARGETS = frozenset(
    {
        "nanobot.config.loader",
        "nanobot.webui.settings_runtime",
        "nanobot.webui.settings_api",
        "nanobot.agent.tools.shell",
        "nanobot.agent.tools.cli_apps",
        "nanobot.agent.tools.rg",
        "nanobot.agent.tools.registry",
        "nanobot.execution.files",
    }
)

EXPLANATION = (
    "id42-work is enabled, so tools.exec.enable and tools.cliApps.enable "
    "are forced off. A shell in this container can still read the session "
    "and speak to id42-work. A WebUI save or a process reload cannot turn "
    "those tools on."
)
SHELL_REFUSAL = (
    "Error: the shell is off while id42-work is enabled. "
    "A shell in this container can still reach the session and the MCP bridge."
)
FILE_REFUSAL = (
    "This path is unavailable while id42-work is enabled. "
    "File tools cannot read the authority key or connector secrets."
)
HOOK_REFUSAL = (
    "This path is unavailable while id42-work is enabled. "
    "File tools cannot change the shell lock or the program files."
)

_installed = False
_disk_cache: tuple[str, int, int, bool] | None = None


def _log(message: str) -> None:
    print(f"id42-agent: {message}", file=sys.stderr)


def _truthy(value: str | None) -> bool:
    return (value or "").strip().lower() in _TRUE


def _engaged() -> bool:
    return os.environ.get(_ENGAGED) == "1"


def _announce() -> None:
    if os.environ.get(_ANNOUNCED) == "1":
        return
    os.environ[_ANNOUNCED] = "1"
    _log(EXPLANATION)


def _pop_shell_env() -> None:
    for name in _SHELL_ENV:
        os.environ.pop(name, None)


def _mark_locked() -> None:
    os.environ[_ENGAGED] = "1"
    _pop_shell_env()


def _mapping(value: object) -> Mapping[str, Any] | None:
    if isinstance(value, Mapping):
        return value
    return None


def work_enabled_document(document: Mapping[str, Any] | None) -> bool:
    """True when the on-disk config registers the id42-work MCP server."""
    if document is None:
        return False
    tools = _mapping(document.get("tools"))
    if tools is None:
        return False
    servers = _mapping(tools.get("mcpServers"))
    if servers is None:
        servers = _mapping(tools.get("mcp_servers"))
    if servers is None:
        return False
    return "id42-work" in servers


def work_enabled_env(env: Mapping[str, str]) -> bool:
    return _truthy(env.get("ID42_WORK_ENABLED"))


def work_enabled(document: Mapping[str, Any] | None, env: Mapping[str, str]) -> bool:
    return work_enabled_env(env) or work_enabled_document(document)


def _object_has_work(obj: object) -> bool:
    tools = getattr(obj, "tools", None)
    servers = getattr(tools, "mcp_servers", None) if tools is not None else None
    if servers is None:
        servers = getattr(obj, "mcp_servers", None)
    if not isinstance(servers, Mapping):
        return False
    return "id42-work" in servers


def _config_path() -> Path:
    loader = sys.modules.get("nanobot.config.loader")
    getter = getattr(loader, "get_config_path", None) if loader is not None else None
    if getter is not None:
        try:
            return Path(getter())
        except (OSError, RuntimeError, TypeError, ValueError):
            pass
    return DEFAULT_CONFIG


def _read_regular_text(path: Path) -> str:
    if path.is_symlink():
        raise OSError(errno.ELOOP, "refusing to follow a symlink", str(path))
    flags = os.O_RDONLY | os.O_CLOEXEC
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    fd = os.open(path, flags)
    with os.fdopen(fd, "r", encoding="utf-8") as handle:
        return handle.read()


def read_config_document(path: Path) -> dict[str, Any] | None:
    try:
        if not path.is_file() or path.is_symlink():
            return None
        document = json.loads(_read_regular_text(path))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None
    if not isinstance(document, dict):
        return None
    return document


def _disk_work_enabled(path: Path | None = None) -> bool:
    global _disk_cache
    target = _config_path() if path is None else path
    key = str(target)
    try:
        info = target.stat()
    except OSError:
        _disk_cache = None
        return False
    token = (key, info.st_mtime_ns, info.st_size)
    if _disk_cache is not None and _disk_cache[:3] == token:
        return _disk_cache[3]
    active = work_enabled_document(read_config_document(target))
    _disk_cache = (*token, active)
    return active


def _work_active(config_obj: object | None = None) -> bool:
    if _engaged() or work_enabled_env(os.environ):
        return True
    if config_obj is not None and _object_has_work(config_obj):
        return True
    return _disk_work_enabled()


def _mcp_env(document: Mapping[str, Any] | None) -> dict[str, str]:
    if document is None:
        return {}
    tools = _mapping(document.get("tools")) or {}
    servers = _mapping(tools.get("mcpServers")) or _mapping(tools.get("mcp_servers")) or {}
    server = _mapping(servers.get("id42-work")) or {}
    env = _mapping(server.get("env")) or {}
    return {str(key): value for key, value in env.items() if isinstance(value, str)}


class SensitivePaths:
    """Files and directories file tools must not open while the lock is on."""

    def __init__(self, files: Iterable[Path], directories: Iterable[Path]) -> None:
        self.files = tuple(files)
        self.directories = tuple(directories)


def sensitive_paths(env: Mapping[str, str], document: Mapping[str, Any] | None) -> SensitivePaths:
    files = [DEFAULT_KEY, Path(str(DEFAULT_KEY) + ".lock")]
    directories = [DEFAULT_SECRETS]
    merged = dict(env)
    merged.update(_mcp_env(document))
    for name in _SECRET_ENV:
        raw = merged.get(name, "").strip()
        if not raw:
            continue
        path = Path(raw)
        files.append(path)
        if name == "ID42_WORK_AUTHORITY_KEY_PATH":
            files.append(Path(str(path) + ".lock"))
    return SensitivePaths(files, directories)


def _proc_sensitive(text: str) -> bool:
    return _PROC_SENSITIVE.match(text) is not None


def _under(path: Path, root: Path) -> bool:
    return path == root or root in path.parents


def _same_file(left: Path, right: Path) -> bool:
    try:
        return left.samefile(right)
    except OSError:
        return False


def path_is_sensitive(path: Path, sensitive: SensitivePaths) -> bool:
    """True for the authority key, secret files, and process-memory files.

    ``Path.resolve`` follows symlinks, and ``samefile`` matches a hard link.
    A path that cannot be resolved is treated as sensitive.
    """
    text = os.fspath(path)
    if _proc_sensitive(text):
        return True
    try:
        resolved = path.resolve()
    except (OSError, RuntimeError, ValueError):
        return True
    if _proc_sensitive(os.fspath(resolved)):
        return True
    for directory in sensitive.directories:
        try:
            root = directory.resolve()
        except (OSError, RuntimeError, ValueError):
            root = directory
        if _under(resolved, root):
            return True
    for candidate in sensitive.files:
        try:
            target = candidate.resolve()
        except (OSError, RuntimeError, ValueError):
            target = candidate
        if resolved == target or _same_file(resolved, candidate):
            return True
    return False


def path_is_protected_write(path: Path) -> bool:
    """True for program files the shell lock depends on."""
    try:
        resolved = Path(path).resolve()
    except (OSError, RuntimeError, ValueError):
        return True
    for root in _WRITE_ROOTS:
        if _under(resolved, root):
            return True
    return False


def _current_sensitive() -> SensitivePaths:
    document = read_config_document(_config_path())
    return sensitive_paths(os.environ, document)


def _read_blocked(path: str | Path) -> bool:
    if not _work_active():
        return False
    return path_is_sensitive(Path(path), _current_sensitive())


def _write_blocked(path: str | Path) -> bool:
    if not _work_active():
        return False
    candidate = Path(path)
    return path_is_sensitive(candidate, _current_sensitive()) or path_is_protected_write(candidate)


def _boundary(message: str) -> BaseException:
    from nanobot.security.workspace_policy import WorkspaceBoundaryError

    return WorkspaceBoundaryError(message)


def _shell_error() -> str:
    from nanobot.agent.tools.base import ToolResult

    return ToolResult.error(SHELL_REFUSAL)


def _force_section(tools: dict[str, Any], key: str, label: str) -> list[str]:
    section = tools.get(key)
    if not isinstance(section, dict):
        tools[key] = {"enable": False}
        return [label]
    if section.get("enable") is False:
        return []
    section["enable"] = False
    return [label]


def force_shell_off(document: dict[str, Any]) -> list[str]:
    """Set the shell and CLI-apps flags false. Return the labels that changed."""
    tools = document.get("tools")
    if not isinstance(tools, dict):
        document["tools"] = {}
        tools = document["tools"]
    changed = _force_section(tools, "exec", "tools.exec.enable")
    changed.extend(_force_section(tools, "cliApps", "tools.cliApps.enable"))
    if "cli_apps" in tools:
        changed.extend(_force_section(tools, "cli_apps", "tools.cli_apps.enable"))
    return changed


def _enable_is_false(section: object) -> bool:
    return isinstance(section, Mapping) and section.get("enable") is False


def _shell_sections_off(tools: Mapping[str, Any], *keys: str) -> bool:
    present = [key for key in keys if key in tools]
    if not present:
        return False
    return all(_enable_is_false(tools.get(key)) for key in present)


def shell_violations(document: Mapping[str, Any] | None, env: Mapping[str, str]) -> list[str]:
    """Describe a shell that would be on. Empty when id42-work is off."""
    if not work_enabled(document, env):
        return []
    problems: list[str] = []
    tools = _mapping(document.get("tools") if document is not None else None) or {}
    if not _shell_sections_off(tools, "exec"):
        problems.append("tools.exec.enable is not false while id42-work is enabled")
    if not _shell_sections_off(tools, "cliApps", "cli_apps"):
        problems.append("tools.cliApps.enable is not false while id42-work is enabled")
    if _truthy(env.get("NANOBOT_TOOLS__EXEC__ENABLE")):
        problems.append("NANOBOT_TOOLS__EXEC__ENABLE is set while id42-work is enabled")
    if _truthy(env.get("NANOBOT_TOOLS__CLI_APPS__ENABLE")):
        problems.append("NANOBOT_TOOLS__CLI_APPS__ENABLE is set while id42-work is enabled")
    return problems


def _open_write(path: Path) -> int:
    """Open a regular file for replacement. Do not follow a symlink.

    ``O_CREAT`` on a file we do not own, in a sticky directory such as
    ``/tmp``, fails with ``EACCES`` when ``fs.protected_regular`` is set.
    A bind-mounted config on a GitHub runner is that case. Retry without
    ``O_CREAT`` so the existing inode can still be rewritten.
    """
    flags = os.O_WRONLY | os.O_TRUNC | os.O_CLOEXEC
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        return os.open(path, flags | os.O_CREAT, 0o600)
    except OSError as exc:
        if exc.errno not in (errno.EACCES, errno.EPERM):
            raise
        return os.open(path, flags)


def _write_bytes(path: Path, payload: bytes) -> None:
    previous = os.umask(0o077)
    try:
        fd = _open_write(path)
    finally:
        os.umask(previous)
    try:
        os.write(fd, payload)
        try:
            os.fchmod(fd, 0o600)
        except OSError:
            # The inode belongs to another user. The bytes are already in place.
            pass
    finally:
        os.close(fd)


def write_config_document(path: Path, document: Mapping[str, Any]) -> None:
    """Replace a regular config file. Refuse a symlink. Fall back to an in-place write."""
    if path.is_symlink():
        raise OSError(errno.ELOOP, "config.json is a symlink", str(path))
    payload = (json.dumps(document, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    temporary = path.with_name(f".{path.name}.id42-lock")
    try:
        _write_bytes(temporary, payload)
        os.replace(temporary, path)
    except OSError:
        temporary.unlink(missing_ok=True)
        _write_bytes(path, payload)
        return
    try:
        os.chmod(path, 0o600)
    except OSError as exc:
        _log(f"could not set mode 0600 on {path.name}: {exc.strerror}")


def persist_shell_off(path: Path) -> list[str]:
    """Force the on-disk flags off. Return the labels that changed."""
    if path.is_symlink() or not path.is_file():
        return []
    document = json.loads(_read_regular_text(path))
    if not isinstance(document, dict):
        raise OSError(errno.EINVAL, "config.json must be a JSON object", str(path))
    if not work_enabled(document, os.environ):
        return []
    changed = force_shell_off(document)
    if changed:
        write_config_document(path, document)
        global _disk_cache
        _disk_cache = None
    return changed


def _force_model(config: object) -> list[str]:
    tools = getattr(config, "tools", None)
    if tools is None:
        return []
    changed: list[str] = []
    exec_config = getattr(tools, "exec", None)
    if exec_config is not None and getattr(exec_config, "enable", False) is not False:
        exec_config.enable = False
        changed.append("tools.exec.enable")
    cli_config = getattr(tools, "cli_apps", None)
    if cli_config is not None and getattr(cli_config, "enable", False) is not False:
        cli_config.enable = False
        changed.append("tools.cliApps.enable")
    return changed


def _requests_shell(values: object) -> bool:
    if not isinstance(values, Mapping):
        return False
    for key in _SHELL_VALUE_KEYS:
        value = values.get(key)
        if value is True or (isinstance(value, str) and _truthy(value)):
            return True
    return False


def tighten_store(store: Path, extra_files: Iterable[Path]) -> None:
    """Make a store that is actually mounted here private to its owner.

    The gateway image does not mount the store. When the path is absent this
    returns without creating it. Mode 0600 does not hide a file from the user
    who owns it. The file-tool guard is what stops that user.
    """
    if not store.exists() and not store.is_symlink():
        return
    if store.is_symlink():
        raise OSError(errno.ELOOP, "id42-work store is a symlink", str(store))
    if store.is_dir():
        os.chmod(store, 0o700)
    secrets = store / "secrets"
    if secrets.is_symlink():
        raise OSError(errno.ELOOP, "secrets directory is a symlink", str(secrets))
    if secrets.is_dir():
        os.chmod(secrets, 0o700)
        for child in secrets.iterdir():
            if child.is_symlink() or not child.is_file():
                continue
            os.chmod(child, 0o600)
    for path in extra_files:
        if path.is_symlink() or not path.is_file():
            continue
        os.chmod(path, 0o600)


def _extra_secret_files(store: Path, env: Mapping[str, str], document: Mapping[str, Any] | None) -> list[Path]:
    """Key and configured secret files. The default key is included only for this store.

    ``sensitive_paths`` always names ``/var/lib/id42-work/authority.key`` so file
    tools deny it. chmod must not touch that path when ``store`` is somewhere else.
    """
    files = [store / "authority.key", store / "authority.key.lock"]
    merged = dict(env)
    merged.update(_mcp_env(document))
    for name in _SECRET_ENV:
        raw = merged.get(name, "").strip()
        if not raw:
            continue
        path = Path(raw)
        files.append(path)
        if name == "ID42_WORK_AUTHORITY_KEY_PATH":
            files.append(Path(str(path) + ".lock"))
    return files


def apply_config(path: Path, env: Mapping[str, str], store: Path) -> str:
    """Force the shell off when id42-work is on. Return ``active`` or ``inactive``."""
    document = read_config_document(path)
    if path.is_symlink():
        raise OSError(errno.ELOOP, "config.json is a symlink", str(path))
    if not work_enabled(document, env):
        return "inactive"
    _mark_locked()
    _announce()
    if document is None:
        raise OSError(errno.EINVAL, "config.json is missing or is not a JSON object", str(path))
    changed = force_shell_off(document)
    if changed:
        write_config_document(path, document)
        _log("rewrote " + ", ".join(changed))
    tighten_store(store, _extra_secret_files(store, env, document))
    return "active"


def _pid1_env() -> Mapping[str, str]:
    try:
        raw = Path("/proc/1/environ").read_bytes()
    except OSError:
        return os.environ
    parsed: dict[str, str] = {}
    for item in raw.split(b"\0"):
        if not item or b"=" not in item:
            continue
        key, value = item.split(b"=", 1)
        try:
            parsed[key.decode("utf-8")] = value.decode("utf-8")
        except UnicodeError:
            continue
    return parsed


def check_config(path: Path) -> int:
    """Read-only. Print ``id42-exec-lock=idle`` or ``id42-exec-lock=locked``."""
    env = _pid1_env()
    if path.is_symlink():
        _log("config.json is a symlink")
        return 1
    try:
        document = json.loads(_read_regular_text(path))
    except FileNotFoundError:
        _log("config.json is missing")
        return 1
    except OSError as exc:
        _log(f"cannot read config.json: {exc.strerror}")
        return 1
    except json.JSONDecodeError:
        _log("config.json is not valid JSON")
        return 1
    if not isinstance(document, dict):
        _log("config.json must be a JSON object")
        return 1
    problems = shell_violations(document, env)
    if not work_enabled(document, env):
        print("id42-exec-lock=idle")
        return 0
    if problems:
        for item in problems:
            _log(item)
        return 1
    print("id42-exec-lock=locked")
    return 0


def _become_nanobot() -> None:
    """Drop to uid 1000 before touching mode 0600 files. Root has no DAC_OVERRIDE."""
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


class _Loader:
    def __init__(self, inner: Any, name: str) -> None:
        self._inner = inner
        self._name = name

    def create_module(self, spec: Any) -> Any:
        create = getattr(self._inner, "create_module", None)
        if create is None:
            return None
        return create(spec)

    def exec_module(self, module: Any) -> None:
        self._inner.exec_module(module)
        _patch_module(self._name, module)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


class _Finder:
    def find_spec(self, fullname: str, path: Any, target: Any = None) -> Any:
        if fullname not in _TARGETS:
            return None
        meta_path = sys.meta_path
        try:
            meta_path.remove(self)
        except ValueError:
            return None
        try:
            import importlib.util

            spec = importlib.util.find_spec(fullname)
        finally:
            if self not in meta_path:
                meta_path.insert(0, self)
        if spec is None or spec.loader is None:
            return None
        if isinstance(spec.loader, _Loader):
            return spec
        spec.loader = _Loader(spec.loader, fullname)
        return spec


def _patch_enabled(cls: type) -> None:
    current = cls.__dict__.get("enabled", getattr(cls, "enabled", None))
    raw = getattr(current, "__func__", current)
    if raw is None or getattr(raw, "_id42_shell_wrapped", False):
        return

    def enabled(cls: type, ctx: object) -> bool:
        if _work_active(getattr(ctx, "config", None)):
            return False
        return raw(cls, ctx)

    enabled._id42_shell_wrapped = True  # type: ignore[attr-defined]
    cls.enabled = classmethod(enabled)  # type: ignore[method-assign]


def _patch_executes(cls: type) -> None:
    for name in ("execute", "execute_to_completion"):
        current = cls.__dict__.get(name)
        if current is None or getattr(current, "_id42_shell_wrapped", False):
            continue

        def make(original: Any) -> Any:
            async def wrapped(self: Any, *args: Any, **kwargs: Any) -> Any:
                if _work_active():
                    return _shell_error()
                return await original(self, *args, **kwargs)

            wrapped._id42_shell_wrapped = True  # type: ignore[attr-defined]
            return wrapped

        setattr(cls, name, make(current))


def _patch_tool_class(cls: type) -> None:
    if not isinstance(cls, type) or getattr(cls, "_id42_shell_locked", False):
        return
    key = getattr(cls, "config_key", None)
    if key not in _BLOCKED_CONFIG_KEYS and cls.__name__ not in {"ExecTool", "CliAppsTool", "RgTool"}:
        return
    if key not in _BLOCKED_CONFIG_KEYS and cls.__name__ == "RgTool":
        # RgTool inherits config_key "exec". Patch it when that attribute is visible.
        if getattr(cls, "config_key", None) != "exec":
            return
    _patch_enabled(cls)
    _patch_executes(cls)
    cls._id42_shell_locked = True  # type: ignore[attr-defined]


def _patch_tool_module(module: Any) -> None:
    for value in vars(module).values():
        if isinstance(value, type):
            _patch_tool_class(value)


def _patch_loader(module: Any) -> None:
    original = module.load_config
    if getattr(original, "_id42_shell_wrapped", False):
        return

    def load_config(*args: Any, **kwargs: Any) -> Any:
        config = original(*args, **kwargs)
        if not _work_active(config):
            return config
        _mark_locked()
        changed = _force_model(config)
        path = kwargs.get("config_path")
        if path is None and args:
            path = args[0]
        target = Path(path) if path is not None else _config_path()
        try:
            changed.extend(persist_shell_off(target))
        except OSError as exc:
            _log(f"could not rewrite config.json: {exc.strerror or exc}")
        if changed:
            _log("kept " + ", ".join(dict.fromkeys(changed)) + " off. " + EXPLANATION)
        else:
            _announce()
        return config

    load_config._id42_shell_wrapped = True  # type: ignore[attr-defined]
    module.load_config = load_config

    original_save = module.save_config
    if getattr(original_save, "_id42_shell_wrapped", False):
        return

    def save_config(config: Any, *args: Any, **kwargs: Any) -> Any:
        if _work_active(config):
            _mark_locked()
            changed = _force_model(config)
            if changed:
                _log("kept " + ", ".join(changed) + " off while saving config. " + EXPLANATION)
        return original_save(config, *args, **kwargs)

    save_config._id42_shell_wrapped = True  # type: ignore[attr-defined]
    module.save_config = save_config


def _patch_settings(module: Any) -> None:
    original = getattr(module, "update_runtime_config", None)
    error_cls = getattr(module, "WebUISettingsError", None)
    if original is None or error_cls is None or getattr(original, "_id42_shell_wrapped", False):
        return

    def update_runtime_config(config: Any, values: Any, *args: Any, **kwargs: Any) -> Any:
        if _work_active(config) and _requests_shell(values):
            raise error_cls(
                "tools.exec.enable and tools.cliApps.enable stay off while id42-work is enabled. "
                + EXPLANATION
            )
        updated = original(config, values, *args, **kwargs)
        target = updated[0] if isinstance(updated, tuple) and updated else updated
        if _work_active(config):
            _mark_locked()
            _force_model(target)
            _force_model(config)
        return updated

    update_runtime_config._id42_shell_wrapped = True  # type: ignore[attr-defined]
    module.update_runtime_config = update_runtime_config


def _patch_settings_api(module: Any) -> None:
    runtime = sys.modules.get("nanobot.webui.settings_runtime")
    current = getattr(runtime, "update_runtime_config", None) if runtime is not None else None
    if current is not None and hasattr(module, "update_runtime_config"):
        module.update_runtime_config = current


def _tool_blocked(tool: object) -> bool:
    name = getattr(tool, "name", "")
    key = getattr(tool, "config_key", "")
    return name in _BLOCKED_TOOL_NAMES or key in _BLOCKED_CONFIG_KEYS


def _patch_registry(module: Any) -> None:
    registry = module.ToolRegistry
    original = registry.register
    if getattr(original, "_id42_shell_wrapped", False):
        return
    refused: set[str] = set()

    def register(self: Any, tool: Any) -> None:
        if _work_active() and _tool_blocked(tool):
            name = str(getattr(tool, "name", "?"))
            if name not in refused:
                refused.add(name)
                _log(f"refusing to register tool {name} while id42-work is enabled")
            return None
        return original(self, tool)

    register._id42_shell_wrapped = True  # type: ignore[attr-defined]
    registry.register = register

    original_execute = registry.execute
    if getattr(original_execute, "_id42_shell_wrapped", False):
        return

    async def execute(self: Any, name: str, params: Any) -> Any:
        if _work_active() and name in _BLOCKED_TOOL_NAMES:
            return _shell_error()
        return await original_execute(self, name, params)

    execute._id42_shell_wrapped = True  # type: ignore[attr-defined]
    registry.execute = execute


def _patch_files(module: Any) -> None:
    files = module.WorkspaceFiles
    if not getattr(files._read_path, "_id42_shell_wrapped", False):
        original_read = files._read_path

        def _read_path(self: Any, path: Any, *args: Any, **kwargs: Any) -> Any:
            if _read_blocked(path):
                raise _boundary(FILE_REFUSAL)
            resolved = original_read(self, path, *args, **kwargs)
            if _read_blocked(resolved):
                raise _boundary(FILE_REFUSAL)
            return resolved

        _read_path._id42_shell_wrapped = True  # type: ignore[attr-defined]
        files._read_path = _read_path

    if not getattr(files.edit_target, "_id42_shell_wrapped", False):
        original_edit = files.edit_target

        def edit_target(self: Any, path: str) -> Any:
            if _write_blocked(path):
                message = HOOK_REFUSAL if path_is_protected_write(path) and not _read_blocked(path) else FILE_REFUSAL
                raise _boundary(message)
            target = original_edit(self, path)
            resolved = getattr(target, "path", None)
            if resolved is not None and _write_blocked(resolved):
                message = (
                    HOOK_REFUSAL
                    if path_is_protected_write(resolved) and not _read_blocked(resolved)
                    else FILE_REFUSAL
                )
                raise _boundary(message)
            return target

        edit_target._id42_shell_wrapped = True  # type: ignore[attr-defined]
        files.edit_target = edit_target

    search = module.FileSearch
    if not getattr(search._read_search_bytes, "_id42_shell_wrapped", False):
        original_bytes = search._read_search_bytes

        def _read_search_bytes(self: Any, path: Any, limit: int, fd: int | None = None, *, checked_parent: bool = False) -> Any:
            if _read_blocked(path):
                return None
            return original_bytes(self, path, limit, fd, checked_parent=checked_parent)

        _read_search_bytes._id42_shell_wrapped = True  # type: ignore[attr-defined]
        search._read_search_bytes = _read_search_bytes

    if not getattr(search._candidate, "_id42_shell_wrapped", False):
        original_candidate = search._candidate

        def _candidate(self: Any, path: Any) -> Any:
            if _read_blocked(path):
                raise _boundary(FILE_REFUSAL)
            resolved = original_candidate(self, path)
            if _read_blocked(resolved):
                raise _boundary(FILE_REFUSAL)
            return resolved

        _candidate._id42_shell_wrapped = True  # type: ignore[attr-defined]
        search._candidate = _candidate


def _patch_module(name: str, module: Any) -> None:
    if name == "nanobot.config.loader":
        _patch_loader(module)
    elif name == "nanobot.webui.settings_runtime":
        _patch_settings(module)
    elif name == "nanobot.webui.settings_api":
        _patch_settings_api(module)
    elif name == "nanobot.agent.tools.registry":
        _patch_registry(module)
    elif name == "nanobot.execution.files":
        _patch_files(module)
    elif name in {"nanobot.agent.tools.shell", "nanobot.agent.tools.cli_apps", "nanobot.agent.tools.rg"}:
        _patch_tool_module(module)


def install() -> None:
    """Install the import hook. Safe to call more than once in one module."""
    global _installed
    if _installed:
        return
    _installed = True
    if work_enabled_env(os.environ) or work_enabled_document(read_config_document(_config_path())):
        _mark_locked()
        _announce()
    if not any(isinstance(finder, _Finder) for finder in sys.meta_path):
        sys.meta_path.insert(0, _Finder())


def _expect(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.lstat().st_mode)


def _self_test() -> None:
    forced = {"tools": {"exec": {"enable": True, "timeout": 10}, "restrictToWorkspace": True}}
    changed = force_shell_off(forced)
    _expect(forced["tools"]["exec"]["enable"] is False, "exec stays a section")
    _expect(forced["tools"]["exec"]["timeout"] == 10, "other exec keys stay")
    _expect(forced["tools"]["cliApps"]["enable"] is False, "cliApps is written")
    _expect("tools.exec.enable" in changed and "tools.cliApps.enable" in changed, "changes are reported")
    _expect(force_shell_off(forced) == [], "a second force is a no-op")

    idle = {"tools": {"exec": {"enable": True}}}
    _expect(shell_violations(idle, {}) == [], "work off is idle")
    active = {"tools": {"mcpServers": {"id42-work": {"command": "id42-work"}}}}
    problems = shell_violations(active, {})
    _expect(any("tools.exec.enable" in item for item in problems), "missing exec is a violation")
    _expect(any("tools.cliApps.enable" in item for item in problems), "missing cliApps is a violation")
    clean = {
        "tools": {
            "exec": {"enable": False},
            "cliApps": {"enable": False},
            "mcpServers": {"id42-work": {"command": "id42-work"}},
        }
    }
    _expect(shell_violations(clean, {}) == [], "explicit false is clean")
    env_problem = shell_violations(clean, {"NANOBOT_TOOLS__EXEC__ENABLE": "true", "ID42_WORK_ENABLED": "true"})
    _expect(any("NANOBOT_TOOLS__EXEC__ENABLE" in item for item in env_problem), "shell env is a violation")
    _expect(work_enabled({}, {"ID42_WORK_ENABLED": "yes"}) is True, "yes is true")
    _expect(work_enabled({}, {"ID42_WORK_ENABLED": "false"}) is False, "false is false")

    import tempfile

    with tempfile.TemporaryDirectory() as raw:
        root = Path(raw)
        key = root / "authority.key"
        key.write_text("key-material\n", encoding="utf-8")
        secret_dir = root / "secrets"
        secret_dir.mkdir()
        secret = secret_dir / "database.url"
        secret.write_text("postgres\n", encoding="utf-8")
        outside = root / "real-secret"
        outside.write_text("outside\n", encoding="utf-8")
        outside.chmod(0o644)
        link = root / "linked-key"
        link.symlink_to(key)
        layout = sensitive_paths(
            {"ID42_WORK_AUTHORITY_KEY_PATH": str(key), "ID42_WORK_DATABASE_URL_FILE": str(outside)},
            None,
        )
        _expect(path_is_sensitive(key, layout), "key path is sensitive")
        _expect(path_is_sensitive(link, layout), "symlink to the key is sensitive")
        _expect(path_is_sensitive(DEFAULT_SECRETS / "database.url", layout), "default secrets directory is sensitive")
        _expect(path_is_sensitive(outside, layout), "configured secret file is sensitive")
        _expect(not path_is_sensitive(root / "notes.txt", layout), "an ordinary file is readable")
        _expect(path_is_sensitive(Path("/proc/self/environ"), layout), "process environ is sensitive")
        _expect(path_is_protected_write(Path("/app/.venv/lib/python3.12/site-packages/zz.pth")), "venv writes are blocked")
        _expect(not path_is_protected_write(root / "notes.txt"), "workspace writes stay available")
        hard = root / "hard-key"
        os.link(key, hard)
        _expect(path_is_sensitive(hard, layout), "hard link to the key is sensitive")

        key.chmod(0o644)
        secret.chmod(0o644)
        secret_dir.chmod(0o755)
        root.chmod(0o755)
        decoy = root / "decoy"
        decoy.write_text("decoy\n", encoding="utf-8")
        decoy.chmod(0o644)
        decoy_link = root / "authority.key"
        # The default name is not this file. Point a symlink at the decoy and
        # ask tighten to chmod that symlink. The target mode must stay 0644.
        skipped = root / "skip-me"
        skipped.symlink_to(decoy)
        tighten_store(root, [key, secret, skipped])
        _expect(_mode(root) == 0o700, "store directory is 0700")
        _expect(_mode(secret_dir) == 0o700, "secrets directory is 0700")
        _expect(_mode(key) == 0o600, "key file is 0600")
        _expect(_mode(secret) == 0o600, "secret file is 0600")
        _expect(_mode(decoy) == 0o644, "chmod does not follow a symlink")

        config = root / "config.json"
        config.write_text(json.dumps({"tools": {"exec": {"enable": True}}}) + "\n", encoding="utf-8")
        status = apply_config(config, {}, root)
        _expect(status == "inactive", "work off does not rewrite")
        _expect(json.loads(config.read_text(encoding="utf-8"))["tools"]["exec"]["enable"] is True, "exec stays as written")

        active_doc = {
            "tools": {
                "exec": {"enable": True},
                "mcpServers": {"id42-work": {"command": "id42-work"}},
                "restrictToWorkspace": True,
            },
            "agents": {"defaults": {"workspace": "/tmp"}},
        }
        config.write_text(json.dumps(active_doc) + "\n", encoding="utf-8")
        previous = os.environ.get("ID42_WORK_ENABLED")
        os.environ["ID42_WORK_ENABLED"] = "true"
        os.environ["NANOBOT_TOOLS__EXEC__ENABLE"] = "true"
        try:
            status = apply_config(config, os.environ, root)
            rewritten = json.loads(config.read_text(encoding="utf-8"))
            _expect("NANOBOT_TOOLS__EXEC__ENABLE" not in os.environ, "apply drops the shell env var")
        finally:
            if previous is None:
                os.environ.pop("ID42_WORK_ENABLED", None)
            else:
                os.environ["ID42_WORK_ENABLED"] = previous
            os.environ.pop("NANOBOT_TOOLS__EXEC__ENABLE", None)
            os.environ.pop(_ENGAGED, None)
            os.environ.pop(_ANNOUNCED, None)
        _expect(status == "active", "work on is active")
        _expect(rewritten["tools"]["exec"]["enable"] is False, "apply forces exec off")
        _expect(rewritten["tools"]["cliApps"]["enable"] is False, "apply forces cliApps off")
        _expect(rewritten["agents"]["defaults"]["workspace"] == "/tmp", "apply keeps other keys")
        _expect(_mode(config) == 0o600, "rewritten config is 0600")

        linked_config = root / "linked-config.json"
        linked_config.symlink_to(config)
        try:
            apply_config(linked_config, {"ID42_WORK_ENABLED": "true"}, root)
        except OSError as exc:
            _expect(exc.errno == errno.ELOOP, "a symlink config is refused")
        else:
            raise AssertionError("a symlink config was rewritten")
        _expect(linked_config.is_symlink(), "symlink config was replaced")
        _expect(json.loads(config.read_text(encoding="utf-8"))["tools"]["exec"]["enable"] is False, "target config stayed forced off")


def _probe(path: Path) -> None:
    """Exercise the nanobot hooks inside the image. Prints ``exec-lock-probe-ok``."""
    import asyncio
    import glob
    import tempfile

    pth_files = glob.glob("/app/.venv/lib/python*/site-packages/~id42-exec-lock.pth")
    if not pth_files:
        raise SystemExit("id42-agent: shell lock pth is missing")

    key_dir = Path(tempfile.mkdtemp(prefix="id42-exec-lock-"))
    key = key_dir / "authority.key"
    key.write_text("probe-key-material\n", encoding="utf-8")
    key.chmod(0o600)
    secret = key_dir / "database.url"
    secret.write_text("probe-database-url\n", encoding="utf-8")
    secret.chmod(0o600)
    workspace = key_dir / "ws"
    workspace.mkdir()
    hello = workspace / "hello.txt"
    hello.write_text("hello\n", encoding="utf-8")
    link = workspace / "key-link"
    link.symlink_to(key)
    hard = workspace / "key-hard"
    os.link(key, hard)

    os.environ["ID42_WORK_ENABLED"] = "true"
    os.environ["ID42_WORK_AUTHORITY_KEY_PATH"] = str(key)
    os.environ["ID42_WORK_DATABASE_URL_FILE"] = str(secret)
    os.environ["NANOBOT_TOOLS__EXEC__ENABLE"] = "true"
    os.environ["NANOBOT_TOOLS__CLI_APPS__ENABLE"] = "true"
    os.environ["ID42_EXEC_LOCK_PROBE_MARKER"] = "probe-marker-do-not-leak"

    from nanobot.agent.tools.registry import ToolRegistry
    from nanobot.agent.tools.shell import ExecTool
    from nanobot.config.loader import load_config
    from nanobot.execution.files import FileSearch, WorkspaceFiles
    from nanobot.security.workspace_policy import WorkspaceBoundaryError
    from nanobot.webui.settings_runtime import WebUISettingsError, update_runtime_config

    config = load_config(path)
    _expect(config.tools.exec.enable is False, "load_config forced exec off")
    _expect(config.tools.cli_apps.enable is False, "load_config forced cli apps off")
    _expect("NANOBOT_TOOLS__EXEC__ENABLE" not in os.environ, "load_config dropped the exec env var")
    _expect("NANOBOT_TOOLS__CLI_APPS__ENABLE" not in os.environ, "load_config dropped the cli env var")
    stored = json.loads(path.read_text(encoding="utf-8"))
    _expect(stored["tools"]["exec"]["enable"] is False, "config file exec is false")
    _expect(stored["tools"]["cliApps"]["enable"] is False, "config file cliApps is false")
    _expect("probe-key-material" not in path.read_text(encoding="utf-8"), "config rewrite omitted the key")

    config.tools.exec.enable = True
    config.tools.cli_apps.enable = True
    from types import SimpleNamespace

    ctx = SimpleNamespace(config=config.tools)
    _expect(ExecTool.enabled(ctx) is False, "ExecTool.enabled stays false")
    tool = ExecTool(working_dir=str(workspace))
    result = asyncio.run(tool.execute(command="id"))
    text = str(result)
    _expect("id42-work" in text, "exec returns the lock explanation")
    _expect("uid=" not in text, "exec did not run")

    registry = ToolRegistry()
    registry.register(tool)
    _expect("exec" not in registry._tools, "registry refuses exec")
    blocked = asyncio.run(registry.execute("exec", {"command": "id"}))
    _expect("id42-work" in str(blocked), "registry execute refuses exec")

    try:
        from nanobot.agent.tools.cli_apps import CliAppsTool
    except ImportError as exc:
        raise SystemExit(f"id42-agent: cli apps tool is missing: {exc}") from exc
    _expect(CliAppsTool.enabled(ctx) is False, "CliAppsTool.enabled stays false")
    cli = CliAppsTool(workspace=workspace)
    cli_result = asyncio.run(cli.execute())
    _expect("id42-work" in str(cli_result), "cli apps execute is refused")

    try:
        update_runtime_config(config, {"tools.exec.enable": True}, local_browser=True)
    except WebUISettingsError as exc:
        _expect("id42-work" in str(exc), "settings error names id42-work")
    else:
        raise SystemExit("id42-agent: WebUI accepted tools.exec.enable")
    try:
        update_runtime_config(config, {"tools.cli_apps.enable": True}, local_browser=True)
    except WebUISettingsError as exc:
        _expect("cliApps" in str(exc), "settings error names cli apps")
    else:
        raise SystemExit("id42-agent: WebUI accepted tools.cli_apps.enable")
    update_runtime_config(config, {"tools.restrict_to_workspace": True}, local_browser=True)
    _expect(config.tools.exec.enable is False, "a harmless save leaves exec off")
    _expect(config.tools.cli_apps.enable is False, "a harmless save leaves cli apps off")

    files = WorkspaceFiles(
        workspace=workspace,
        allowed_dir=None,
        restrict_to_workspace=False,
        builtin_skills=key_dir / "skills",
        plugin_skill_roots=lambda *_args: (),
    )
    (key_dir / "skills").mkdir()
    readable = files.read_file(str(hello))
    with readable.open() as opened:
        stream, _size = opened
        hello_bytes = stream.read()
    _expect(hello_bytes == b"hello\n", "an ordinary file still reads")
    for blocked_path in (key, secret, link, hard, Path("/proc/self/environ")):
        try:
            files.read_file(str(blocked_path))
        except WorkspaceBoundaryError:
            pass
        else:
            raise SystemExit(f"id42-agent: file tool read {blocked_path.name}")
    try:
        files.edit_target(str(key))
    except WorkspaceBoundaryError:
        pass
    else:
        raise SystemExit("id42-agent: file tool could write the authority key")
    pth_target = Path(pth_files[0]).with_name("zz-id42-evil.pth")
    try:
        files.edit_target(str(pth_target))
    except WorkspaceBoundaryError as exc:
        _expect("shell lock" in str(exc), "venv write names the shell lock")
    else:
        raise SystemExit("id42-agent: file tool could write a pth")
    package_target = Path("/opt/id42-agent/id42_agent/exec_lock.py")
    try:
        files.edit_target(str(package_target))
    except WorkspaceBoundaryError:
        pass
    else:
        raise SystemExit("id42-agent: file tool could rewrite the shell lock")

    search = FileSearch(workspace, True, files._read_path, ())
    found = search._read_search_bytes(link, 4096)
    payload = getattr(found, "data", None)
    if isinstance(payload, (bytes, str)) and "probe-key-material" in str(payload):
        raise SystemExit("id42-agent: search read the authority key")
    marker = os.environ["ID42_EXEC_LOCK_PROBE_MARKER"]
    try:
        env_file = files.read_file("/proc/self/environ")
        env_text = env_file.read_bytes().decode("utf-8", errors="replace")
    except WorkspaceBoundaryError:
        env_text = ""
    _expect(marker not in env_text, "file tools did not return process environ")
    print("exec-lock-probe-ok")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Keep the nanobot shell off while id42-work is enabled.")
    parser.add_argument("--apply", action="store_true", help="rewrite config.json when id42-work is enabled")
    parser.add_argument("--check", action="store_true", help="read-only check of config.json and pid 1")
    parser.add_argument("--probe", action="store_true", help="exercise the nanobot hooks")
    parser.add_argument("--self-test", action="store_true", help="run the host checks")
    parser.add_argument("--config", default=str(DEFAULT_CONFIG))
    parser.add_argument("--store", default=str(DEFAULT_STORE))
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(list(sys.argv[1:] if argv is None else argv))
    modes = sum(1 for flag in (args.apply, args.check, args.probe, args.self_test) if flag)
    if modes != 1:
        parser.error("choose one of --apply, --check, --probe, or --self-test")
    if args.self_test:
        _self_test()
        print("exec-lock-self-test-ok")
        return 0
    if os.geteuid() == 0:
        _become_nanobot()
    config_path = Path(args.config)
    if args.apply:
        try:
            status = apply_config(config_path, os.environ, Path(args.store))
        except OSError as exc:
            _log(exc.strerror or str(exc))
            return 1
        print(status)
        return 0
    if args.check:
        return check_config(config_path)
    _probe(config_path)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except AssertionError as exc:
        _log(str(exc))
        raise SystemExit(1) from exc
else:
    # Imported from the nanobot site-packages .pth. ``python -m`` also imports
    # this module before executing it as __main__; install is idempotent there
    # only within one module object, so both copies may run. The patches are
    # guarded by function attributes.
    if "--self-test" not in sys.argv:
        try:
            install()
        except Exception as exc:
            _log(f"shell lock hook failed: {exc}")
            if work_enabled_env(os.environ):
                raise

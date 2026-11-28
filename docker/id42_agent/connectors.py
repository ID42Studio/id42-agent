"""Optional Odoo and GitHub works for the default factory.

Both stay unregistered unless the matching flag is true. Credentials come from
the environment or from a mode 0600 file. This module does not import either
connector until that flag is on, so a missing package cannot break the
default works.

Input and output models are module-level classes. id42-work stores them as
``module:qualname`` and imports that class in the next process. A class
nested in ``_install_odoo`` cannot be imported after the process exits.

Host scripts import this module with the system interpreter, which does not
have the id42-work virtualenv. Pydantic is imported only when it is already
installed. ``configured_work_ids`` does not need it.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path
from typing import ClassVar, Protocol

WORK_ODOO_SEARCH = "odoo.search"
WORK_ODOO_CREATE = "odoo.create"
WORK_ODOO_WRITE = "odoo.write"
WORK_ODOO_MESSAGE = "odoo.message.post"
WORK_GITHUB_REPO = "github.repo.get"
WORK_GITHUB_ISSUE = "github.issue.create"
WORK_GITHUB_ISSUE_LIST = "github.issue.list"
WORK_GITHUB_ISSUE_GET = "github.issue.get"
WORK_GITHUB_ISSUE_COMMENT = "github.issue.comment"
WORK_GITHUB_LABEL = "github.label.add"
WORK_GITHUB_PULL_LIST = "github.pull.list"
WORK_GITHUB_PULL_GET = "github.pull.get"
WORK_VERSION = "1.0.0"

ODOO_SEARCH_READ = "odoo.record.search_read"
ODOO_CREATE = "odoo.record.create"
ODOO_WRITE = "odoo.record.write"
ODOO_MESSAGE_POST = "odoo.message.post"
GITHUB_REPO_GET = "github.repo.get"
GITHUB_ISSUE_CREATE = "github.issue.create"
GITHUB_ISSUE_LIST = "github.issue.list"
GITHUB_ISSUE_GET = "github.issue.get"
GITHUB_ISSUE_COMMENT = "github.issue.comment"
GITHUB_LABEL_ADD = "github.label.add"
GITHUB_PULL_LIST = "github.pull.list"
GITHUB_PULL_GET = "github.pull.get"

_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off", ""}
_FORBIDDEN_ROOTS = (Path("/home"), Path("/root"))
_DEFAULT_OPERATION_LOG = "/var/lib/id42-work/github-operations.sqlite"
_PROVIDERS: list[object] = []
# Replaced by install(). Validators read these at start_execution. The provider
# checks the same lists again when the capability runs.
_read_models: frozenset[str] = frozenset()
_write_models: frozenset[str] = frozenset()
_message_models: frozenset[str] = frozenset()
_repositories: frozenset[str] = frozenset()

try:
    from pydantic import BaseModel, Field, field_validator
except ImportError:  # host doctor lists work ids and does not have this venv
    BaseModel = None  # type: ignore[misc, assignment]
    Field = None  # type: ignore[misc, assignment]
    field_validator = None  # type: ignore[misc, assignment]


class _ClosableProvider(Protocol):
    async def aclose(self) -> None: ...


def flag_enabled(name: str, environ: Mapping[str, str] | None = None) -> bool:
    """True only for an explicit true/yes/on/1. Empty is false."""
    env = os.environ if environ is None else environ
    value = env.get(name, "").strip().lower()
    if value in _FALSE:
        return False
    if value in _TRUE:
        return True
    raise RuntimeError(f"{name} must be true or false")


def message_models(environ: Mapping[str, str] | None = None) -> list[str]:
    """Chatter models. A blank ``ID42_WORK_ODOO_MESSAGE_MODELS`` uses the write models."""
    env = os.environ if environ is None else environ
    raw = env.get("ID42_WORK_ODOO_MESSAGE_MODELS", "")
    if raw.strip():
        return _csv(raw, "ID42_WORK_ODOO_MESSAGE_MODELS")
    return _csv(env.get("ID42_WORK_ODOO_WRITE_MODELS", ""), "ID42_WORK_ODOO_WRITE_MODELS")


def configured_work_ids(environ: Mapping[str, str] | None = None) -> tuple[str, ...]:
    """Work ids the factory registers for this environment, sorted."""
    env = os.environ if environ is None else environ
    ids = ["echo", "note", "note.list"]
    if flag_enabled("ID42_WORK_ODOO_ENABLED", env):
        ids.append(WORK_ODOO_SEARCH)
        if _csv(env.get("ID42_WORK_ODOO_WRITE_MODELS", ""), "ID42_WORK_ODOO_WRITE_MODELS"):
            ids.append(WORK_ODOO_CREATE)
            ids.append(WORK_ODOO_WRITE)
        if message_models(env):
            ids.append(WORK_ODOO_MESSAGE)
    if flag_enabled("ID42_WORK_GITHUB_ENABLED", env):
        ids.extend(
            (
                WORK_GITHUB_REPO,
                WORK_GITHUB_ISSUE,
                WORK_GITHUB_ISSUE_LIST,
                WORK_GITHUB_ISSUE_GET,
                WORK_GITHUB_ISSUE_COMMENT,
                WORK_GITHUB_LABEL,
                WORK_GITHUB_PULL_LIST,
                WORK_GITHUB_PULL_GET,
            )
        )
    return tuple(sorted(ids))


def execution_grants(environ: Mapping[str, str] | None = None) -> frozenset[str]:
    """Capability names the execution actor needs for the registered connector works.

    Approve and reconcile grants are never included. ``github.pull.comment``
    stays ungranted. There is no unlink, merge, push, or delete capability.
    """
    env = os.environ if environ is None else environ
    grants: set[str] = set()
    if flag_enabled("ID42_WORK_ODOO_ENABLED", env):
        grants.add(ODOO_SEARCH_READ)
        if _csv(env.get("ID42_WORK_ODOO_WRITE_MODELS", ""), "ID42_WORK_ODOO_WRITE_MODELS"):
            grants.add(ODOO_CREATE)
            grants.add(ODOO_WRITE)
        if message_models(env):
            grants.add(ODOO_MESSAGE_POST)
    if flag_enabled("ID42_WORK_GITHUB_ENABLED", env):
        grants.update(
            {
                GITHUB_REPO_GET,
                GITHUB_ISSUE_CREATE,
                GITHUB_ISSUE_LIST,
                GITHUB_ISSUE_GET,
                GITHUB_ISSUE_COMMENT,
                GITHUB_LABEL_ADD,
                GITHUB_PULL_LIST,
                GITHUB_PULL_GET,
            }
        )
    return frozenset(grants)


def install(
    registry: object,
    capabilities: object,
    policies: dict[tuple[str, str], object],
    *,
    odoo_transport: object | None = None,
    github_transport: object | None = None,
) -> None:
    """Register connector works when their flags are on. Transports are for tests."""
    if flag_enabled("ID42_WORK_ODOO_ENABLED"):
        _install_odoo(registry, capabilities, policies, transport=odoo_transport)
    if flag_enabled("ID42_WORK_GITHUB_ENABLED"):
        _install_github(registry, capabilities, policies, transport=github_transport)


def close_providers() -> None:
    """Close connector clients opened by :func:`install`."""
    import asyncio

    pending = list(_PROVIDERS)
    _PROVIDERS.clear()

    async def _close() -> None:
        for item in pending:
            closer = getattr(item, "aclose", None)
            if closer is not None:
                await closer()

    if pending:
        try:
            asyncio.run(_close())
        except RuntimeError:
            pass


def _require_models() -> None:
    if BaseModel is None:
        raise RuntimeError("connector works need pydantic from the id42-work virtualenv")


def _install_odoo(
    registry: object,
    capabilities: object,
    policies: dict[tuple[str, str], object],
    *,
    transport: object | None,
) -> None:
    global _read_models, _write_models, _message_models
    _require_models()
    try:
        from datetime import timedelta

        from id42_work import AutonomyLevel, ExecutionLimits
        from id42_work_odoo import OdooConfig, OdooConfigError, OdooProvider, OdooRequestError
    except ImportError as exc:
        raise RuntimeError(
            "ID42_WORK_ODOO_ENABLED is true but id42-work-odoo is not installed "
            "in /opt/id42-work/venv"
        ) from exc

    read_models = _csv(os.environ.get("ID42_WORK_ODOO_READ_MODELS", ""), "ID42_WORK_ODOO_READ_MODELS")
    if not read_models:
        raise RuntimeError("ID42_WORK_ODOO_READ_MODELS is required when Odoo is enabled")
    write_models = _csv(
        os.environ.get("ID42_WORK_ODOO_WRITE_MODELS", ""),
        "ID42_WORK_ODOO_WRITE_MODELS",
    )
    chatter = message_models()
    missing = [model for model in [*write_models, *chatter] if model not in read_models]
    if missing:
        raise RuntimeError(
            "ID42_WORK_ODOO_WRITE_MODELS and ID42_WORK_ODOO_MESSAGE_MODELS "
            "must also be listed in ID42_WORK_ODOO_READ_MODELS"
        )
    read_fields = _read_fields(os.environ.get("ID42_WORK_ODOO_READ_FIELDS", ""), read_models)
    for model in read_models:
        allowed = read_fields.get(model) if read_fields else None
        if allowed is not None and "name" not in allowed:
            raise RuntimeError("ID42_WORK_ODOO_READ_FIELDS must include name for each listed model")
    try:
        config = OdooConfig.from_env()
    except OdooConfigError as exc:
        raise RuntimeError(str(exc)) from None

    _read_models = frozenset(read_models)
    _write_models = frozenset(write_models)
    _message_models = frozenset(chatter)
    try:
        provider = OdooProvider(
            config,
            read_models=read_models,
            write_models=write_models,
            read_fields=read_fields,
            message_models=chatter,
            transport=transport,  # type: ignore[arg-type]
        )
    except (OdooConfigError, OdooRequestError) as exc:
        raise RuntimeError(str(exc)) from None
    _PROVIDERS.append(provider)
    capabilities.add(provider)  # type: ignore[attr-defined]
    limits = ExecutionLimits(timeout=timedelta(seconds=30))
    _add(
        registry,
        policies,
        _work(
            WORK_ODOO_SEARCH,
            "Search Odoo records",
            (
                "Search one allow-listed Odoo model by name. Read-only. "
                "An empty allow-list denies every model. No unlink."
            ),
            OdooSearchIn,
            OdooSearchOut,
            frozenset({ODOO_SEARCH_READ}),
            AutonomyLevel.AUTONOMOUS,
        ),
        OdooSearch(),
        AutonomyLevel.AUTONOMOUS,
        frozenset({ODOO_SEARCH_READ}),
        limits,
    )
    if write_models:
        _add(
            registry,
            policies,
            _work(
                WORK_ODOO_CREATE,
                "Create an Odoo record",
                (
                    "Create one record with a name on an allow-listed model. "
                    "Supervised: the call waits for approval. There is no unlink."
                ),
                OdooCreateIn,
                OdooCreateOut,
                frozenset({ODOO_CREATE}),
                AutonomyLevel.SUPERVISED,
            ),
            OdooCreate(),
            AutonomyLevel.SUPERVISED,
            frozenset({ODOO_CREATE}),
            limits,
        )
        _add(
            registry,
            policies,
            _work(
                WORK_ODOO_WRITE,
                "Write an Odoo record",
                (
                    "Write the name of one record on an allow-listed model. "
                    "Supervised: the call waits for approval. There is no unlink."
                ),
                OdooWriteIn,
                OdooWriteOut,
                frozenset({ODOO_WRITE}),
                AutonomyLevel.SUPERVISED,
            ),
            OdooWrite(),
            AutonomyLevel.SUPERVISED,
            frozenset({ODOO_WRITE}),
            limits,
        )
    if chatter:
        _add(
            registry,
            policies,
            _work(
                WORK_ODOO_MESSAGE,
                "Post an Odoo chatter note",
                (
                    "Post one plain-text note on a record whose model is on the chatter "
                    "allow-list. Supervised: the call waits for approval. There is no unlink."
                ),
                OdooMessageIn,
                OdooMessageOut,
                frozenset({ODOO_MESSAGE_POST}),
                AutonomyLevel.SUPERVISED,
            ),
            OdooMessage(),
            AutonomyLevel.SUPERVISED,
            frozenset({ODOO_MESSAGE_POST}),
            limits,
        )


def _install_github(
    registry: object,
    capabilities: object,
    policies: dict[tuple[str, str], object],
    *,
    transport: object | None,
) -> None:
    global _repositories
    _require_models()
    try:
        from datetime import timedelta

        from id42_work import AutonomyLevel, ExecutionLimits
        from id42_work_github import GithubConfig, GithubConfigError, GithubProvider
    except ImportError as exc:
        raise RuntimeError(
            "ID42_WORK_GITHUB_ENABLED is true but id42-work-github is not installed "
            "in /opt/id42-work/venv"
        ) from exc

    repositories = _csv(
        os.environ.get("ID42_WORK_GITHUB_REPOSITORIES", ""),
        "ID42_WORK_GITHUB_REPOSITORIES",
    )
    if not repositories:
        raise RuntimeError("ID42_WORK_GITHUB_REPOSITORIES is required when GitHub is enabled")
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    token_file = os.environ.get("ID42_WORK_GITHUB_TOKEN_FILE", "").strip()
    if token and token_file:
        raise RuntimeError("set GITHUB_TOKEN or ID42_WORK_GITHUB_TOKEN_FILE, not both")
    if not token and not token_file:
        raise RuntimeError("GITHUB_TOKEN or ID42_WORK_GITHUB_TOKEN_FILE is required when GitHub is enabled")
    log_path = os.environ.get("ID42_WORK_GITHUB_OPERATION_LOG", "").strip() or _DEFAULT_OPERATION_LOG
    _absolute_file(log_path, "ID42_WORK_GITHUB_OPERATION_LOG")
    payload: dict[str, object] = {
        "repositories": repositories,
        "operation_log": log_path,
        "timeout_seconds": 20,
        "trust_env": False,
    }
    if token_file:
        _absolute_file(token_file, "ID42_WORK_GITHUB_TOKEN_FILE")
        payload["token_file"] = token_file
        payload["token_env"] = None
    try:
        config = GithubConfig.model_validate(payload)
    except (GithubConfigError, ValueError) as exc:
        raise RuntimeError("GitHub connector settings were refused") from exc

    _repositories = frozenset(name.casefold() for name in repositories)
    try:
        provider = GithubProvider(config, transport=transport)  # type: ignore[arg-type]
    except GithubConfigError as exc:
        raise RuntimeError("GitHub connector settings were refused") from exc
    _PROVIDERS.append(provider)
    capabilities.add(provider)  # type: ignore[attr-defined]
    limits = ExecutionLimits(timeout=timedelta(seconds=30))
    reads = (
        (
            WORK_GITHUB_REPO,
            "Read a GitHub repository",
            (
                "Read one repository on the allow-list. Read-only. "
                "A repository that is not listed is refused before any request is sent."
            ),
            GithubRepoIn,
            GithubRepoOut,
            frozenset({GITHUB_REPO_GET}),
            GithubRepo(),
        ),
        (
            WORK_GITHUB_ISSUE_LIST,
            "List GitHub issues",
            "List issues in one allow-listed repository. Read-only. Pull requests in that feed are omitted.",
            GithubIssueListIn,
            GithubIssueListOut,
            frozenset({GITHUB_ISSUE_LIST}),
            GithubIssueList(),
        ),
        (
            WORK_GITHUB_ISSUE_GET,
            "Read a GitHub issue",
            "Read one issue in an allow-listed repository. Read-only. A pull request number is rejected.",
            GithubIssueGetIn,
            GithubIssueGetOut,
            frozenset({GITHUB_ISSUE_GET}),
            GithubIssueGet(),
        ),
        (
            WORK_GITHUB_PULL_LIST,
            "List GitHub pull requests",
            "List pull requests in one allow-listed repository. Read-only. This work cannot merge.",
            GithubPullListIn,
            GithubPullListOut,
            frozenset({GITHUB_PULL_LIST}),
            GithubPullList(),
        ),
        (
            WORK_GITHUB_PULL_GET,
            "Read a GitHub pull request",
            "Read one pull request in an allow-listed repository. Read-only. This work cannot merge.",
            GithubPullGetIn,
            GithubPullGetOut,
            frozenset({GITHUB_PULL_GET}),
            GithubPullGet(),
        ),
    )
    writes = (
        (
            WORK_GITHUB_ISSUE,
            "Open a GitHub issue",
            (
                "Open one issue on an allow-listed repository. Supervised: the call waits "
                "for approval. This work cannot merge, close, delete, or push."
            ),
            GithubIssueIn,
            GithubIssueOut,
            frozenset({GITHUB_ISSUE_CREATE}),
            GithubIssue(),
        ),
        (
            WORK_GITHUB_ISSUE_COMMENT,
            "Comment on a GitHub issue",
            (
                "Comment on one issue in an allow-listed repository. Supervised: the call "
                "waits for approval. This work cannot merge, close, delete, or push."
            ),
            GithubIssueCommentIn,
            GithubIssueCommentOut,
            frozenset({GITHUB_ISSUE_COMMENT}),
            GithubIssueComment(),
        ),
        (
            WORK_GITHUB_LABEL,
            "Add a GitHub label",
            (
                "Add one existing label to an issue in an allow-listed repository. "
                "Supervised: the call waits for approval. This work does not create the "
                "label definition and cannot merge, close, delete, or push."
            ),
            GithubLabelIn,
            GithubLabelOut,
            frozenset({GITHUB_LABEL_ADD}),
            GithubLabel(),
        ),
    )
    for work_id, name, description, schema_in, schema_out, caps, executor in reads:
        _add(
            registry,
            policies,
            _work(
                work_id,
                name,
                description,
                schema_in,
                schema_out,
                caps,
                AutonomyLevel.AUTONOMOUS,
            ),
            executor,
            AutonomyLevel.AUTONOMOUS,
            caps,
            limits,
        )
    for work_id, name, description, schema_in, schema_out, caps, executor in writes:
        _add(
            registry,
            policies,
            _work(
                work_id,
                name,
                description,
                schema_in,
                schema_out,
                caps,
                AutonomyLevel.SUPERVISED,
            ),
            executor,
            AutonomyLevel.SUPERVISED,
            caps,
            limits,
        )


def _work(
    work_id: str,
    name: str,
    description: str,
    schema_in: object,
    schema_out: object,
    capabilities: frozenset[str],
    autonomy: object,
) -> object:
    from id42_work import Work

    return Work(
        id=work_id,
        version=WORK_VERSION,
        name=name,
        description=description,
        input_schema=schema_in,
        output_schema=schema_out,
        required_capabilities=capabilities,
        autonomy_ceiling=autonomy,
    )


def _add(
    registry: object,
    policies: dict[tuple[str, str], object],
    work: object,
    executor: object,
    autonomy: object,
    capabilities: frozenset[str],
    limits: object,
) -> None:
    from id42_work import Policy

    registry.register(work, executor=executor)  # type: ignore[attr-defined]
    work_id = str(getattr(work, "id"))
    policies[(work_id, WORK_VERSION)] = Policy(
        id=work_id,
        version=WORK_VERSION,
        autonomy=autonomy,
        allowed_capabilities=capabilities,
        execution_limits=limits,
    )


def _csv(raw: str, label: str) -> list[str]:
    if not raw.strip():
        return []
    items: list[str] = []
    for part in raw.split(","):
        item = part.strip()
        if not item:
            raise RuntimeError(f"{label} has an empty entry")
        if item in items:
            raise RuntimeError(f"{label} lists {item} more than once")
        items.append(item)
    return items


def _read_fields(raw: str, read_models: list[str]) -> dict[str, list[str]] | None:
    text = raw.strip()
    if not text:
        return None
    parsed: dict[str, list[str]] = {}
    for part in text.split(";"):
        model, separator, fields = part.partition(":")
        model = model.strip()
        if not separator or not model or not fields.strip():
            raise RuntimeError(
                "ID42_WORK_ODOO_READ_FIELDS must be model:field,field;model:field"
            )
        if model not in read_models:
            raise RuntimeError(
                "ID42_WORK_ODOO_READ_FIELDS names a model that is not in ID42_WORK_ODOO_READ_MODELS"
            )
        names = _csv(fields, "ID42_WORK_ODOO_READ_FIELDS")
        if model in parsed:
            raise RuntimeError(f"ID42_WORK_ODOO_READ_FIELDS lists {model} more than once")
        parsed[model] = names
    return parsed


def _absolute_file(value: str, label: str) -> None:
    path = Path(value)
    if not path.is_absolute() or path.name in {"", ".", ".."}:
        raise RuntimeError(f"{label} must be an absolute file path")
    for root in _FORBIDDEN_ROOTS:
        if path == root or root in path.parents:
            raise RuntimeError(f"{label} must not live under /home or /root")


def _require_model(value: str, allowed: frozenset[str]) -> str:
    if value not in allowed:
        raise ValueError(f"model {value!r} is not in the allow-list")
    return value


def _require_repository(value: str) -> str:
    if value.casefold() not in _repositories:
        raise ValueError(f"repository {value!r} is not in the allow-list")
    return value


def _mapping(payload: object, label: str) -> dict[str, object]:
    if not isinstance(payload, dict):
        raise RuntimeError(f"{label} returned no object")
    return payload


def _record_id(payload: Mapping[str, object], key: str, label: str) -> int:
    value = payload.get(key)
    if isinstance(value, bool) or not isinstance(value, int):
        raise RuntimeError(f"{label} returned no record id")
    return value


def _id_list(payload: Mapping[str, object], key: str, label: str) -> list[int]:
    value = payload.get(key)
    if not isinstance(value, list) or not value:
        raise RuntimeError(f"{label} returned no record id")
    found: list[int] = []
    for item in value:
        if isinstance(item, bool) or not isinstance(item, int):
            raise RuntimeError(f"{label} returned no record id")
        found.append(item)
    return found


def _numbers(rows: object, label: str) -> list[int]:
    if not isinstance(rows, list):
        raise RuntimeError(f"{label} returned no list")
    numbers: list[int] = []
    for row in rows:
        if not isinstance(row, dict):
            raise RuntimeError(f"{label} returned a row that is not an object")
        number = row.get("number")
        if isinstance(number, bool) or not isinstance(number, int):
            raise RuntimeError(f"{label} returned no number")
        numbers.append(number)
    return numbers


if BaseModel is not None:

    class _ModelInput(BaseModel):
        model: str = Field(min_length=1, max_length=128)
        allowlist_kind: ClassVar[str] = "read"

        @field_validator("model")
        @classmethod
        def _allow_model(cls, value: str) -> str:
            allowed = {
                "read": _read_models,
                "write": _write_models,
                "message": _message_models,
            }[cls.allowlist_kind]
            return _require_model(value, allowed)

    class _RepoInput(BaseModel):
        repository: str = Field(min_length=1, max_length=200)

        @field_validator("repository")
        @classmethod
        def _allow_repository(cls, value: str) -> str:
            return _require_repository(value)

    class OdooSearchIn(_ModelInput):
        name: str = Field(min_length=1, max_length=200)
        limit: int = Field(default=20, ge=1, le=80)

    class OdooSearchOut(BaseModel):
        count: int
        names: list[str]

    class OdooCreateIn(_ModelInput):
        allowlist_kind: ClassVar[str] = "write"
        name: str = Field(min_length=1, max_length=200)

    class OdooCreateOut(BaseModel):
        model: str
        record_id: int

    class OdooWriteIn(_ModelInput):
        allowlist_kind: ClassVar[str] = "write"
        record_id: int = Field(ge=1)
        name: str = Field(min_length=1, max_length=200)

    class OdooWriteOut(BaseModel):
        model: str
        record_id: int

    class OdooMessageIn(_ModelInput):
        allowlist_kind: ClassVar[str] = "message"
        record_id: int = Field(ge=1)
        body: str = Field(min_length=1, max_length=4000)

    class OdooMessageOut(BaseModel):
        model: str
        record_id: int
        message_id: int

    class GithubRepoIn(_RepoInput):
        pass

    class GithubRepoOut(BaseModel):
        name: str
        full_name: str

    class GithubIssueIn(_RepoInput):
        title: str = Field(min_length=1, max_length=200)
        body: str = Field(default="", max_length=4000)

    class GithubIssueOut(BaseModel):
        number: int
        html_url: str

    class GithubIssueListIn(_RepoInput):
        state: str = Field(default="open", pattern="^(open|closed|all)$")
        limit: int = Field(default=20, ge=1, le=100)

    class GithubIssueListOut(BaseModel):
        count: int
        numbers: list[int]

    class GithubIssueGetIn(_RepoInput):
        number: int = Field(ge=1)

    class GithubIssueGetOut(BaseModel):
        number: int
        title: str
        html_url: str

    class GithubIssueCommentIn(_RepoInput):
        number: int = Field(ge=1)
        body: str = Field(min_length=1, max_length=4000)

    class GithubIssueCommentOut(BaseModel):
        comment_id: int
        html_url: str

    class GithubLabelIn(_RepoInput):
        number: int = Field(ge=1)
        label: str = Field(min_length=1, max_length=50)

    class GithubLabelOut(BaseModel):
        label: str
        present: bool

    class GithubPullListIn(_RepoInput):
        state: str = Field(default="open", pattern="^(open|closed|all)$")
        limit: int = Field(default=20, ge=1, le=100)

    class GithubPullListOut(BaseModel):
        count: int
        numbers: list[int]

    class GithubPullGetIn(_RepoInput):
        number: int = Field(ge=1)

    class GithubPullGetOut(BaseModel):
        number: int
        title: str
        html_url: str


class OdooSearch:
    async def execute(self, input_data: OdooSearchIn, context: object) -> OdooSearchOut:
        payload = _mapping(
            await context.invoke(  # type: ignore[attr-defined]
                ODOO_SEARCH_READ,
                action_id="search",
                params={
                    "model": input_data.model,
                    "domain": [["name", "ilike", input_data.name]],
                    "fields": ["name"],
                    "limit": input_data.limit,
                },
            ),
            "odoo search",
        )
        records = payload.get("records")
        if not isinstance(records, list):
            raise RuntimeError("odoo search returned no records")
        names: list[str] = []
        for row in records:
            if isinstance(row, dict) and isinstance(row.get("name"), str):
                names.append(row["name"])
        return OdooSearchOut(count=len(records), names=names)


class OdooCreate:
    async def execute(self, input_data: OdooCreateIn, context: object) -> OdooCreateOut:
        payload = _mapping(
            await context.invoke(  # type: ignore[attr-defined]
                ODOO_CREATE,
                action_id="create",
                params={"model": input_data.model, "values": {"name": input_data.name}},
            ),
            "odoo create",
        )
        ids = payload.get("ids")
        if (
            not isinstance(ids, list)
            or len(ids) != 1
            or isinstance(ids[0], bool)
            or not isinstance(ids[0], int)
        ):
            raise RuntimeError("odoo create returned no record id")
        return OdooCreateOut(model=str(payload.get("model") or input_data.model), record_id=ids[0])


class OdooWrite:
    async def execute(self, input_data: OdooWriteIn, context: object) -> OdooWriteOut:
        payload = _mapping(
            await context.invoke(  # type: ignore[attr-defined]
                ODOO_WRITE,
                action_id="write",
                params={
                    "model": input_data.model,
                    "ids": [input_data.record_id],
                    "values": {"name": input_data.name},
                },
            ),
            "odoo write",
        )
        ids = _id_list(payload, "ids", "odoo write")
        return OdooWriteOut(model=str(payload.get("model") or input_data.model), record_id=ids[0])


class OdooMessage:
    async def execute(self, input_data: OdooMessageIn, context: object) -> OdooMessageOut:
        payload = _mapping(
            await context.invoke(  # type: ignore[attr-defined]
                ODOO_MESSAGE_POST,
                action_id="post",
                params={
                    "model": input_data.model,
                    "res_id": input_data.record_id,
                    "body": input_data.body,
                },
            ),
            "odoo message",
        )
        messages = _id_list(payload, "message_ids", "odoo message")
        return OdooMessageOut(
            model=str(payload.get("model") or input_data.model),
            record_id=input_data.record_id,
            message_id=messages[0],
        )


class GithubRepo:
    async def execute(self, input_data: GithubRepoIn, context: object) -> GithubRepoOut:
        payload = _mapping(
            await context.invoke(  # type: ignore[attr-defined]
                GITHUB_REPO_GET,
                action_id="read",
                params={"repository": input_data.repository},
            ),
            "github repo.get",
        )
        name = payload.get("name")
        full_name = payload.get("full_name")
        if not isinstance(name, str) or not isinstance(full_name, str):
            raise RuntimeError("github repo.get returned no name")
        return GithubRepoOut(name=name, full_name=full_name)


class GithubIssue:
    async def execute(self, input_data: GithubIssueIn, context: object) -> GithubIssueOut:
        created = _mapping(
            await context.invoke(  # type: ignore[attr-defined]
                GITHUB_ISSUE_CREATE,
                action_id="open",
                params={
                    "repository": input_data.repository,
                    "title": input_data.title,
                    "body": input_data.body,
                },
            ),
            "github issue.create",
        )
        number = created.get("number")
        html_url = created.get("html_url")
        if isinstance(number, bool) or not isinstance(number, int) or not isinstance(html_url, str):
            raise RuntimeError("github issue.create returned no issue")
        return GithubIssueOut(number=number, html_url=html_url)


class GithubIssueList:
    async def execute(self, input_data: GithubIssueListIn, context: object) -> GithubIssueListOut:
        payload = _mapping(
            await context.invoke(  # type: ignore[attr-defined]
                GITHUB_ISSUE_LIST,
                action_id="list",
                params={
                    "repository": input_data.repository,
                    "state": input_data.state,
                    "page": 1,
                    "per_page": input_data.limit,
                },
            ),
            "github issue.list",
        )
        numbers = _numbers(payload.get("issues"), "github issue.list")
        return GithubIssueListOut(count=len(numbers), numbers=numbers)


class GithubIssueGet:
    async def execute(self, input_data: GithubIssueGetIn, context: object) -> GithubIssueGetOut:
        payload = _mapping(
            await context.invoke(  # type: ignore[attr-defined]
                GITHUB_ISSUE_GET,
                action_id="read",
                params={"repository": input_data.repository, "issue_number": input_data.number},
            ),
            "github issue.get",
        )
        number = _record_id(payload, "number", "github issue.get")
        title = payload.get("title")
        html_url = payload.get("html_url")
        if not isinstance(title, str) or not isinstance(html_url, str):
            raise RuntimeError("github issue.get returned no issue")
        return GithubIssueGetOut(number=number, title=title, html_url=html_url)


class GithubIssueComment:
    async def execute(
        self, input_data: GithubIssueCommentIn, context: object
    ) -> GithubIssueCommentOut:
        payload = _mapping(
            await context.invoke(  # type: ignore[attr-defined]
                GITHUB_ISSUE_COMMENT,
                action_id="comment",
                params={
                    "repository": input_data.repository,
                    "issue_number": input_data.number,
                    "body": input_data.body,
                },
            ),
            "github issue.comment",
        )
        comment_id = _record_id(payload, "comment_id", "github issue.comment")
        html_url = payload.get("html_url")
        if not isinstance(html_url, str):
            raise RuntimeError("github issue.comment returned no comment")
        return GithubIssueCommentOut(comment_id=comment_id, html_url=html_url)


class GithubLabel:
    async def execute(self, input_data: GithubLabelIn, context: object) -> GithubLabelOut:
        payload = _mapping(
            await context.invoke(  # type: ignore[attr-defined]
                GITHUB_LABEL_ADD,
                action_id="label",
                params={
                    "repository": input_data.repository,
                    "issue_number": input_data.number,
                    "label": input_data.label,
                },
            ),
            "github label.add",
        )
        label = payload.get("label")
        if not isinstance(label, str) or payload.get("present") is not True:
            raise RuntimeError("github label.add returned no label")
        return GithubLabelOut(label=label, present=True)


class GithubPullList:
    async def execute(self, input_data: GithubPullListIn, context: object) -> GithubPullListOut:
        payload = _mapping(
            await context.invoke(  # type: ignore[attr-defined]
                GITHUB_PULL_LIST,
                action_id="list",
                params={
                    "repository": input_data.repository,
                    "state": input_data.state,
                    "page": 1,
                    "per_page": input_data.limit,
                },
            ),
            "github pull.list",
        )
        numbers = _numbers(payload.get("pulls"), "github pull.list")
        return GithubPullListOut(count=len(numbers), numbers=numbers)


class GithubPullGet:
    async def execute(self, input_data: GithubPullGetIn, context: object) -> GithubPullGetOut:
        payload = _mapping(
            await context.invoke(  # type: ignore[attr-defined]
                GITHUB_PULL_GET,
                action_id="read",
                params={"repository": input_data.repository, "pull_number": input_data.number},
            ),
            "github pull.get",
        )
        number = _record_id(payload, "number", "github pull.get")
        title = payload.get("title")
        html_url = payload.get("html_url")
        if not isinstance(title, str) or not isinstance(html_url, str):
            raise RuntimeError("github pull.get returned no pull request")
        return GithubPullGetOut(number=number, title=title, html_url=html_url)

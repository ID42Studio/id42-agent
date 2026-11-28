"""Read connector executions back from a new process.

``id42-work`` stores each input and output model as ``module:qualname``.
A class created inside ``_install_odoo`` cannot be imported after the process
that defined it has exited, so ``get_execution`` and ``list_executions`` fail
and an approval cannot resume the write. This module starts one autonomous
read and one supervised write, exits, then opens the same SQLite file in a
second interpreter and approves the write. HTTP is a fake in both processes.
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
from datetime import timedelta
from pathlib import Path
from uuid import UUID

import httpx

import id42_agent.mcp_host as host
from id42_agent.connector_probe import _GitHub, _arm_connectors, _block_network, _load_fake_odoo
from id42_work import ExecutionStatus


def cross_process() -> None:
    """Start executions in one process and read them back in another."""
    root = Path("/tmp/id42-connector-reload")
    if root.exists():
        import shutil

        shutil.rmtree(root)
    root.mkdir(mode=0o700)
    os.chmod(root, 0o700)
    try:
        _worker("start", root)
        text = _worker("resume", root)
        if "get_execution=ok" not in text or "list_executions=ok" not in text:
            raise SystemExit("connector reload did not read the stored executions")
        if "resumed=COMPLETED" not in text:
            raise SystemExit("connector reload did not resume the approved write")
        if "probe-token-not-secret" in text or "odoo-probe-key" in text:
            raise SystemExit("connector reload printed a credential")
        # The child stdout is captured above. Repeat the markers here so the
        # image build and the smoke log can see them.
        print("get_execution=ok")
        print("list_executions=ok")
        print("resumed=COMPLETED")
    finally:
        import shutil

        shutil.rmtree(root, ignore_errors=True)


def _worker(phase: str, root: Path) -> str:
    completed = subprocess.run(
        [sys.executable, "-m", "id42_agent.connector_reload", phase, str(root)],
        check=False,
        capture_output=True,
        text=True,
    )
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or f"{phase} failed").strip()
        raise SystemExit(detail[-2000:])
    return completed.stdout + completed.stderr


def _prepare(root: Path) -> None:
    _block_network()
    os.environ["ID42_WORK_STORAGE"] = "sqlite"
    os.environ.pop("ID42_WORK_DATABASE_URL", None)
    os.environ["ID42_WORK_STORE"] = str(root / "work.sqlite")
    os.environ["ID42_WORK_AUTHORITY_KEY_PATH"] = str(root / "authority.key")
    os.environ["ID42_WORK_GITHUB_OPERATION_LOG"] = str(root / "github.sqlite")
    _arm_connectors(root)


async def _start() -> None:
    fake = _load_fake_odoo()()
    fake.records["res.partner"] = {1: {"id": 1, "name": "Acme"}}
    github = _GitHub()
    runner, authority, storage = host.open_host(
        odoo_transport=fake,
        github_transport=httpx.MockTransport(github),
    )
    try:
        actor = host.issue_agent(authority)
        looked = await runner.run(
            work_id="odoo.search",
            version="1.0.0",
            input_data={"model": "res.partner", "name": "Acme"},
            actor=actor,
        )
        looked.raise_for_status()
        if looked.status is not ExecutionStatus.COMPLETED:
            raise SystemExit(f"reload read status {looked.status}")
        waiting = await runner.run(
            work_id="odoo.create",
            version="1.0.0",
            input_data={"model": "res.partner", "name": "Ada"},
            actor=actor,
            idempotency_key="odoo-reload-create",
        )
        if waiting.status is not ExecutionStatus.WAITING_APPROVAL:
            raise SystemExit(f"reload write status {waiting.status}")
        repo = await runner.run(
            work_id="github.repo.get",
            version="1.0.0",
            input_data={"repository": "acme/widgets"},
            actor=actor,
        )
        repo.raise_for_status()
        issue = await runner.run(
            work_id="github.issue.create",
            version="1.0.0",
            input_data={"repository": "acme/widgets", "title": "Governed"},
            actor=actor,
            idempotency_key="github-reload-issue",
        )
        if issue.status is not ExecutionStatus.WAITING_APPROVAL:
            raise SystemExit(f"reload issue status {issue.status}")
        if any(method == "load" for _model, method, _args, _kw in fake.calls):
            raise SystemExit("reload create ran before the process exited")
        if any(method == "POST" for method, _path in github.calls):
            raise SystemExit("reload issue ran before the process exited")
    finally:
        storage.close()
        from id42_agent.connectors import close_providers

        close_providers()
    print("reload-started")


async def _resume() -> None:
    fake = _load_fake_odoo()()
    fake.records["res.partner"] = {1: {"id": 1, "name": "Acme"}}
    github = _GitHub()
    runner, authority, storage = host.open_host(
        odoo_transport=fake,
        github_transport=httpx.MockTransport(github),
    )
    try:
        listed = await runner.list_executions()
        by_work = {item.work_id: item for item in listed}
        for work_id in ("odoo.search", "odoo.create", "github.repo.get", "github.issue.create"):
            if work_id not in by_work:
                raise SystemExit(f"list_executions is missing {work_id}")
        search = await runner.get(UUID(str(by_work["odoo.search"].execution_id)))
        create = await runner.get(UUID(str(by_work["odoo.create"].execution_id)))
        repo = await runner.get(UUID(str(by_work["github.repo.get"].execution_id)))
        issue = await runner.get(UUID(str(by_work["github.issue.create"].execution_id)))
        if search is None or create is None or repo is None or issue is None:
            raise SystemExit("get_execution returned nothing")
        if search.status is not ExecutionStatus.COMPLETED or search.outcome is None:
            raise SystemExit(f"stored read status {search.status}")
        if search.outcome.output.count != 1 or search.outcome.output.names != ["Acme"]:
            raise SystemExit("stored read output did not round-trip")
        if repo.status is not ExecutionStatus.COMPLETED or repo.outcome is None:
            raise SystemExit(f"stored repo status {repo.status}")
        if repo.outcome.output.name != "widgets":
            raise SystemExit("stored repo output did not round-trip")
        if create.status is not ExecutionStatus.WAITING_APPROVAL:
            raise SystemExit(f"stored create status {create.status}")
        if issue.status is not ExecutionStatus.WAITING_APPROVAL:
            raise SystemExit(f"stored issue status {issue.status}")
        print("get_execution=ok")
        print("list_executions=ok")
        actor = host.issue_agent(authority)
        reviewer = authority.issue(
            actor_id=host.OPERATOR_ID,
            tenant_id=host.TENANT_ID,
            grants=frozenset({"approve:odoo.create", "approve:github.issue.create"}),
            ttl=timedelta(minutes=5),
        )
        resumed = []
        for execution in (create, issue):
            done = await _approve_and_resume(runner, execution.execution_id, actor, reviewer)
            if done.status is not ExecutionStatus.COMPLETED or done.outcome is None:
                raise SystemExit(f"resume of {execution.work_id} status {done.status}")
            resumed.append(done)
        if resumed[0].outcome.output.record_id < 1:
            raise SystemExit("resumed create did not return a record id")
        if resumed[1].outcome.output.number != 1:
            raise SystemExit("resumed issue did not return a number")
        if not any(method == "load" for _model, method, _args, _kw in fake.calls):
            raise SystemExit("approved create did not call Odoo")
        if not any(method == "POST" for method, _path in github.calls):
            raise SystemExit("approved issue did not call GitHub")
        print("resumed=COMPLETED")
    finally:
        storage.close()
        from id42_agent.connectors import close_providers

        close_providers()


async def _approve_and_resume(
    runner: object, execution_id: UUID, actor: object, reviewer: object
) -> object:
    execution = await runner.get(execution_id)  # type: ignore[attr-defined]
    for _ in range(4):
        if execution is None:
            raise SystemExit("execution disappeared during resume")
        if execution.status is ExecutionStatus.COMPLETED:
            return execution
        if execution.status is not ExecutionStatus.WAITING_APPROVAL:
            raise SystemExit(f"resume stopped in {execution.status}")
        pending = await runner.approvals.list_pending(execution_id)  # type: ignore[attr-defined]
        if not pending:
            raise SystemExit("waiting execution has no pending approval")
        for item in pending:
            await runner.approvals.approve(  # type: ignore[attr-defined]
                item.approval_id, reviewer=reviewer, reason="reload"
            )
        execution = await runner.resume(execution_id, actor=actor)  # type: ignore[attr-defined]
    raise SystemExit("resume did not finish")


def main() -> None:
    if len(sys.argv) != 3 or sys.argv[1] not in {"start", "resume"}:
        raise SystemExit("usage: python -m id42_agent.connector_reload start|resume ROOT")
    root = Path(sys.argv[2])
    _prepare(root)
    if sys.argv[1] == "start":
        asyncio.run(_start())
    else:
        asyncio.run(_resume())


if __name__ == "__main__":
    main()

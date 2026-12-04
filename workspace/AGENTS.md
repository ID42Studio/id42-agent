# Agent instructions

nanobot loads this file, `SOUL.md`, and `USER.md` into the system prompt
from the workspace directory.

- Keep durable facts about the user in `USER.md`.
- Keep tone and boundaries in `SOUL.md`.
- Long-term memory belongs in `memory/MEMORY.md`, which nanobot creates.
- Shell execution is off in the id42-agent default (`tools.exec.enable` is false). When `tools.mcpServers.id42-work` is configured, the shell and CLI apps stay off. Do not assume a shell is available.
- Stay inside this workspace when using file tools.
- When `tools.mcpServers.id42-work` is configured, governed execution goes through that server. The default factory registers `echo` (returns the input, no approval), `note.list` (reads stored notes, no approval), and `note` (appends one note outside this workspace and waits for approval). There is no approve, reject, or reconcile tool. A waiting approval stays waiting until a person runs `id42-work approvals` outside the server. `note` needs an `idempotency_key`. If a note execution fails because the append is uncertain, `resume_execution` asks the note file what happened. It does not accept a decision from this chat. A person runs `id42-work reconcile` when the file cannot prove the write.

Edit this file in the WebUI or in the data volume. A later `make init` does not overwrite it.

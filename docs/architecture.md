# Architecture

The dependency direction is `models/config/errors -> database/patches -> service -> MCP and CLI adapters`. Domain and service modules never import MCP. `Database` creates short-lived connections, enables foreign keys, and exposes explicit transactions. `MemoryService` owns policy and all state transitions. FastMCP and Typer translate typed inputs and stable error envelopes only.

A mutation acquires a SQLite immediate transaction, checks idempotency, validates every operation against the state produced by preceding operations, writes the patch/version/evidence rows, synchronizes FTS, stores the replay response, and commits. Any exception rolls back the whole unit. Rollback is administrative and allowed only when every affected memory is still at the exact version written by the target patch.

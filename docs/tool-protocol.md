# MCP tool protocol

The six model-facing tools are `memory_record_event`, `memory_search`, `memory_read`,
`memory_apply`, `memory_history`, and `memory_patch_read`. Pydantic produces strict JSON schemas;
unknown fields are forbidden.

## Workflow and mutation meanings

1. Record immutable user evidence with `memory_record_event`.
2. Search with `memory_search` and read the complete current state with `memory_read`.
3. Submit one or more semantic operations to `memory_apply`.
4. Inspect immutable versions with `memory_history` and the generated diff/evidence links with
   `memory_patch_read`.

`memory_apply` accepts `operations` plus an optional `idempotency_key`. ADD requires `subject`,
`content`, evidence IDs, and a reason. UPDATE and SUPERSEDE require `memory_id`, `expected_version`,
`new_content`, evidence IDs, and a reason under default policy. UPDATE refines or expands current
information; SUPERSEDE records that the prior state became outdated. REMOVE requires the existing
identity/version/evidence/reason and is a soft deletion. Removed records disappear from default search;
`include_removed` exposes them.

Every request is one SQLite transaction. A final-operation failure leaves no versions, patches, evidence
links, current-memory changes, or FTS residue. An identical idempotency-key replay returns the committed
response; changing the payload with the same key returns `CONFLICT`. The server generates unified diffs.
Rollback, configuration, raw SQL, filesystem paths, and caller-supplied diff text are not accepted.

Generated diffs represent the effective active-memory projection, not merely stored content. Soft
removal retains content internally for immutable audit history but projects the memory as `/dev/null`.
Administrative restoration of a removed memory therefore produces a `/dev/null`-to-active-version diff.

## Error layers

- Protocol/schema errors: malformed arguments rejected by FastMCP/Pydantic, including missing required
  schema fields and invalid operation discriminators. These are MCP tool errors (`isError=true`).
- Domain errors: structurally valid requests that violate MemoryPatch rules. The MCP call succeeds and
  returns `{"ok": false, "error": {"code": "...", "message": "...", "details": {}}}`.
- Unexpected internal exceptions: genuine MCP tool errors. Only `MemoryPatchError` subclasses are
  converted to domain envelopes.

Default-policy examples include `POLICY_VIOLATION` for empty evidence or disallowed roles, `NOT_FOUND`
for unknown evidence, `CONFLICT` for duplicates or idempotency-key misuse, `VALIDATION_ERROR` for an
invalid FTS expression, and `VERSION_CONFLICT` for a stale `expected_version`. A version conflict's
details contain memory ID, expected version, current version, and current content, and commits nothing.

## Read and evidence boundaries

Search-before-write and read-before-write are required agent protocol behavior. The server does not
track or prove a prior read. `expected_version` provides deterministic optimistic concurrency, so a
caller that already knows the correct identity and version can mutate directly. Read-attestation tokens,
leases, and client identity are outside version one.

Evidence linkage proves which permitted immutable event was cited. It does not prove semantic entailment
between the event and proposed memory, and it does not prove factual truth. Version one deliberately has
no model, heuristic entailment checker, or factual verifier.

Empty content is rejected by default; non-empty whitespace is preserved. Maximum content sizes are
runtime policy constraints rather than fixed JSON-schema maxima. Evidence IDs and `expected_version`
are structurally representable as empty/omitted because policies can relax them, but default policy
rejects empty evidence and missing versions for existing-memory mutations.

Administrative rollback is CLI-only. It preserves the original patch, creates a linked reversal patch
and new versions, and refuses reversal when later dependent changes make it unsafe. A rollback patch may
itself be rolled back while it remains the latest eligible patch; the reversal uses the same effective-
state diff rules.

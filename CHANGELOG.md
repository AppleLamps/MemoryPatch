# Changelog

## 0.1.0 - 2026-07-22

- Initial deterministic SQLite/FTS5 memory service, MCP tools, administrative CLI, version history, idempotency, and safe rollback.
- Corrected the MCP search adapter so successful list results are returned as structured tool content.
- Added official-client conformance coverage for all six tools, schemas, domain/protocol errors,
  optimistic concurrency, idempotency, atomicity, removal visibility, Unicode diffs, and evidence limits.
- Clarified read-before-write enforcement, evidence non-entailment, rollback safety, HTTP exposure, and
  wheel installation boundaries.
- Added reproducible artifact and clean-wheel release verification instructions.

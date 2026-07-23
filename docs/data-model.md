# Data model

`events` are immutable evidence with optional unique external IDs. `memories` is the current projection; `memory_versions` is append-only history. `patches` groups one atomic request and stores its generated diff. `patch_operations` preserves semantic intent and version edges. `evidence_links` joins operations to events. `idempotency_records` stores request hash and original response. `memory_fts` indexes the current projection, including removed rows so administrative status-inclusive search remains possible.

Soft removal preserves content in `memories` and `memory_versions` for audit and rollback. Patch diffs
describe the externally effective active-memory projection instead: an active version is a file and a
removed version is absent (`/dev/null`). Consequently, removing an active memory produces an
active-version-to-`/dev/null` diff, while restoring a removed memory produces a `/dev/null`-to-active-
version diff even though both immutable stored versions retain the same content.

Migration SQL is explicit and versioned in `src/memorypatch/migrations`. Timestamps are UTC ISO-8601 strings. Metadata uses canonical, size-bounded JSON. Foreign keys are enabled on every connection.

# Data model

`events` are immutable evidence with optional unique external IDs. `memories` is the current projection; `memory_versions` is append-only history. `patches` groups one atomic request and stores its generated diff. `patch_operations` preserves semantic intent and version edges. `evidence_links` joins operations to events. `idempotency_records` stores request hash and original response. `memory_fts` indexes the current projection, including removed rows so administrative status-inclusive search remains possible.

Migration SQL is explicit and versioned in `src/memorypatch/migrations`. Timestamps are UTC ISO-8601 strings. Metadata uses canonical, size-bounded JSON. Foreign keys are enabled on every connection.

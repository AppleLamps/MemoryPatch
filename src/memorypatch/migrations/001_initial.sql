CREATE TABLE events (
    event_id TEXT PRIMARY KEY,
    external_id TEXT UNIQUE,
    role TEXT NOT NULL CHECK (role IN ('user','assistant','tool','system')),
    content TEXT NOT NULL,
    source_timestamp TEXT,
    content_hash TEXT NOT NULL,
    source TEXT,
    metadata_json TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE patches (
    patch_id TEXT PRIMARY KEY,
    idempotency_key TEXT UNIQUE,
    status TEXT NOT NULL CHECK (status IN ('committed','rolled_back')),
    request_hash TEXT NOT NULL,
    unified_diff TEXT NOT NULL,
    created_at TEXT NOT NULL,
    rollback_of_patch_id TEXT REFERENCES patches(patch_id),
    rolled_back_by_patch_id TEXT REFERENCES patches(patch_id)
);

CREATE TABLE memories (
    memory_id TEXT PRIMARY KEY,
    subject TEXT NOT NULL,
    current_content TEXT NOT NULL,
    current_version INTEGER NOT NULL CHECK (current_version >= 1),
    status TEXT NOT NULL CHECK (status IN ('active','removed')),
    metadata_json TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE patch_operations (
    operation_id TEXT PRIMARY KEY,
    patch_id TEXT NOT NULL REFERENCES patches(patch_id),
    operation_index INTEGER NOT NULL,
    operation_type TEXT NOT NULL CHECK (operation_type IN ('ADD','UPDATE','SUPERSEDE','REMOVE','ROLLBACK')),
    memory_id TEXT NOT NULL REFERENCES memories(memory_id),
    prior_version INTEGER,
    new_version INTEGER NOT NULL,
    reason TEXT NOT NULL,
    UNIQUE (patch_id, operation_index)
);

CREATE TABLE memory_versions (
    memory_id TEXT NOT NULL REFERENCES memories(memory_id),
    version INTEGER NOT NULL CHECK (version >= 1),
    content TEXT NOT NULL,
    semantic_operation TEXT NOT NULL CHECK (semantic_operation IN ('ADD','UPDATE','SUPERSEDE','REMOVE','ROLLBACK')),
    patch_id TEXT NOT NULL REFERENCES patches(patch_id),
    created_at TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('active','removed')),
    PRIMARY KEY (memory_id, version)
);

CREATE TABLE evidence_links (
    operation_id TEXT NOT NULL REFERENCES patch_operations(operation_id),
    event_id TEXT NOT NULL REFERENCES events(event_id),
    PRIMARY KEY (operation_id, event_id)
);

CREATE TABLE idempotency_records (
    idempotency_key TEXT PRIMARY KEY,
    request_hash TEXT NOT NULL,
    patch_id TEXT NOT NULL REFERENCES patches(patch_id),
    response_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE VIRTUAL TABLE memory_fts USING fts5(
    memory_id UNINDEXED,
    subject,
    content,
    status UNINDEXED,
    tokenize = 'unicode61'
);

CREATE INDEX idx_events_hash ON events(content_hash);
CREATE INDEX idx_memories_subject ON memories(subject);
CREATE INDEX idx_memories_status_updated ON memories(status, updated_at);
CREATE INDEX idx_versions_patch ON memory_versions(patch_id);
CREATE INDEX idx_patch_ops_memory ON patch_operations(memory_id, new_version);
CREATE INDEX idx_evidence_event ON evidence_links(event_id);

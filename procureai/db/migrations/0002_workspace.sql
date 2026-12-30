CREATE TABLE requisition_lifecycle (
    requisition_id TEXT PRIMARY KEY REFERENCES requisitions(requisition_id),
    status TEXT NOT NULL CHECK(status IN ('draft','submitted','under_review','approved','rejected','completed')),
    requirements TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);
CREATE TABLE procurement_events (
    id INTEGER PRIMARY KEY,
    action TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    details TEXT NOT NULL DEFAULT ''
);
CREATE TABLE knowledge_documents (
    document_id TEXT PRIMARY KEY,
    filename TEXT NOT NULL,
    sha256 TEXT NOT NULL UNIQUE,
    pages INTEGER NOT NULL,
    chunks INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    content BLOB NOT NULL
);

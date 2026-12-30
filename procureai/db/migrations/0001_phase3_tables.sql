CREATE TABLE IF NOT EXISTS schema_migrations (
    version TEXT PRIMARY KEY,
    applied_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS documents (
    document_id TEXT PRIMARY KEY,
    source_filename TEXT NOT NULL,
    storage_key TEXT NOT NULL UNIQUE,
    file_format TEXT NOT NULL CHECK (file_format IN ('pdf', 'xlsx')),
    media_type TEXT NOT NULL,
    size_bytes INTEGER NOT NULL CHECK (size_bytes > 0),
    sha256 TEXT NOT NULL UNIQUE,
    synthetic INTEGER NOT NULL CHECK (synthetic IN (0, 1)),
    status TEXT NOT NULL CHECK (status IN ('uploaded', 'extracted', 'needs_review', 'rejected', 'failed')),
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS document_pages (
    location_id INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id TEXT NOT NULL REFERENCES documents(document_id),
    page_number INTEGER,
    sheet_name TEXT,
    cell_reference TEXT,
    text_content TEXT NOT NULL,
    CHECK (
        (page_number IS NOT NULL AND sheet_name IS NULL AND cell_reference IS NULL)
        OR (page_number IS NULL AND sheet_name IS NOT NULL AND cell_reference IS NOT NULL)
    )
);

CREATE TABLE IF NOT EXISTS document_extractions (
    extraction_id TEXT PRIMARY KEY,
    document_id TEXT NOT NULL REFERENCES documents(document_id),
    provider TEXT NOT NULL,
    model TEXT,
    schema_version TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('complete', 'partial', 'needs_review', 'failed')),
    output_json TEXT NOT NULL,
    validation_json TEXT NOT NULL,
    human_review_required INTEGER NOT NULL CHECK (human_review_required IN (0, 1)),
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS document_field_values (
    field_value_id TEXT PRIMARY KEY,
    extraction_id TEXT NOT NULL REFERENCES document_extractions(extraction_id),
    field_path TEXT NOT NULL,
    original_value TEXT,
    validated_value_json TEXT,
    page_number INTEGER,
    sheet_name TEXT,
    cell_reference TEXT,
    confidence REAL CHECK (confidence IS NULL OR (confidence >= 0 AND confidence <= 1)),
    validation_status TEXT NOT NULL,
    review_status TEXT NOT NULL,
    review_reason TEXT
);

CREATE TABLE IF NOT EXISTS document_quote_links (
    link_id TEXT PRIMARY KEY,
    document_id TEXT NOT NULL REFERENCES documents(document_id),
    extraction_id TEXT NOT NULL REFERENCES document_extractions(extraction_id),
    quote_id TEXT REFERENCES quotes(quote_id),
    extracted_quotation_number TEXT,
    match_status TEXT NOT NULL CHECK (match_status IN ('unmatched', 'candidate', 'confirmed', 'rejected')),
    created_at TEXT NOT NULL,
    UNIQUE (document_id, quote_id)
);

CREATE TABLE IF NOT EXISTS supplier_performance (
    performance_id TEXT PRIMARY KEY,
    supplier_id TEXT NOT NULL REFERENCES suppliers(supplier_id),
    period_start TEXT,
    period_end TEXT,
    receipt_count INTEGER,
    on_time_rate REAL,
    average_delay_days REAL,
    quality_pass_rate REAL,
    reliability_score REAL,
    data_status TEXT NOT NULL CHECK (data_status IN ('available', 'unavailable', 'partial')),
    source_note TEXT,
    created_at TEXT NOT NULL,
    CHECK (on_time_rate IS NULL OR (on_time_rate >= 0 AND on_time_rate <= 1)),
    CHECK (quality_pass_rate IS NULL OR (quality_pass_rate >= 0 AND quality_pass_rate <= 1))
);

CREATE TABLE IF NOT EXISTS anomaly_results (
    anomaly_result_id TEXT PRIMARY KEY,
    quote_line_id TEXT NOT NULL REFERENCES quote_lines(quote_line_id),
    model_version TEXT NOT NULL,
    anomaly_score REAL NOT NULL,
    is_anomaly INTEGER NOT NULL CHECK (is_anomaly IN (0, 1)),
    severity TEXT NOT NULL CHECK (severity IN ('low', 'medium', 'high')),
    explanation_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS anomaly_evaluation_samples (
    sample_id TEXT PRIMARY KEY,
    source_quote_line_id TEXT NOT NULL REFERENCES quote_lines(quote_line_id),
    sample_date TEXT NOT NULL,
    features_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS anomaly_ground_truth (
    sample_id TEXT PRIMARY KEY REFERENCES anomaly_evaluation_samples(sample_id),
    anomaly_type TEXT NOT NULL,
    injected INTEGER NOT NULL CHECK (injected IN (0, 1)),
    true_label INTEGER NOT NULL CHECK (true_label IN (0, 1)),
    rationale TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS agent_execution_logs (
    execution_id TEXT PRIMARY KEY,
    workflow_id TEXT NOT NULL,
    agent_name TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('started', 'succeeded', 'failed', 'skipped')),
    duration_ms INTEGER,
    error_code TEXT,
    output_summary_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS procurement_recommendations (
    recommendation_id TEXT PRIMARY KEY,
    requisition_id TEXT NOT NULL REFERENCES requisitions(requisition_id),
    outcome TEXT NOT NULL CHECK (outcome IN (
        'RECOMMENDED', 'NEEDS_HUMAN_REVIEW', 'INSUFFICIENT_DATA',
        'POLICY_EXCEPTION', 'NO_ELIGIBLE_SUPPLIER'
    )),
    selected_quote_id TEXT REFERENCES quotes(quote_id),
    details_json TEXT NOT NULL,
    human_review_required INTEGER NOT NULL CHECK (human_review_required = 1),
    review_status TEXT NOT NULL CHECK (review_status IN ('pending', 'approved', 'rejected')),
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS human_review_records (
    review_id TEXT PRIMARY KEY,
    recommendation_id TEXT REFERENCES procurement_recommendations(recommendation_id),
    extraction_id TEXT REFERENCES document_extractions(extraction_id),
    action TEXT NOT NULL CHECK (action IN ('approved', 'rejected', 'needs_changes')),
    reviewer TEXT NOT NULL,
    comments TEXT,
    created_at TEXT NOT NULL,
    CHECK (recommendation_id IS NOT NULL OR extraction_id IS NOT NULL)
);

CREATE INDEX IF NOT EXISTS idx_documents_sha ON documents(sha256);
CREATE INDEX IF NOT EXISTS idx_extractions_document ON document_extractions(document_id, created_at);
CREATE INDEX IF NOT EXISTS idx_document_fields_path ON document_field_values(extraction_id, field_path);
CREATE INDEX IF NOT EXISTS idx_supplier_performance_supplier ON supplier_performance(supplier_id, period_end);
CREATE INDEX IF NOT EXISTS idx_anomaly_results_quote_line ON anomaly_results(quote_line_id, created_at);
CREATE INDEX IF NOT EXISTS idx_agent_logs_workflow ON agent_execution_logs(workflow_id, created_at);
CREATE INDEX IF NOT EXISTS idx_recommendations_req ON procurement_recommendations(requisition_id, created_at);
CREATE INDEX IF NOT EXISTS idx_human_review_recommendation ON human_review_records(recommendation_id, created_at);

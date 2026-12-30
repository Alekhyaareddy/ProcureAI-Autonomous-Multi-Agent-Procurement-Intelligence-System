CREATE TABLE recommendation_signoffs (
    recommendation_id TEXT NOT NULL REFERENCES procurement_recommendations(recommendation_id),
    role TEXT NOT NULL,
    reviewer TEXT NOT NULL COLLATE NOCASE,
    created_at TEXT NOT NULL,
    PRIMARY KEY (recommendation_id, role),
    UNIQUE (recommendation_id, reviewer)
);

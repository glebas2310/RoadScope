CREATE TABLE areas (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, geometry TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE road_segments (
    id TEXT PRIMARY KEY, osm_way_id TEXT NOT NULL, name TEXT NOT NULL, highway_type TEXT,
    coordinates TEXT NOT NULL, length_m REAL NOT NULL CHECK (length_m > 0)
);
CREATE TABLE area_segments (
    area_id TEXT REFERENCES areas ON DELETE CASCADE, segment_id TEXT REFERENCES road_segments,
    PRIMARY KEY (area_id, segment_id)
);
CREATE TABLE source_cache (
    key TEXT PRIMARY KEY, payload TEXT NOT NULL, updated_at REAL NOT NULL
);
CREATE TABLE mapillary_images (
    id TEXT PRIMARY KEY, metadata TEXT NOT NULL, fetched_at TEXT NOT NULL
);
CREATE TABLE model_registry (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, weights_path TEXT NOT NULL, sha256 TEXT NOT NULL,
    format TEXT NOT NULL, classes TEXT NOT NULL, metadata TEXT NOT NULL, imported_at TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 0 CHECK (active IN (0, 1))
);
CREATE UNIQUE INDEX one_active_model ON model_registry(active) WHERE active = 1;
CREATE TABLE analysis_runs (
    id TEXT PRIMARY KEY, area_id TEXT REFERENCES areas ON DELETE SET NULL,
    area_name TEXT, area_geojson TEXT, model_id TEXT NOT NULL REFERENCES model_registry,
    model_snapshot TEXT NOT NULL, status TEXT NOT NULL, started_at TEXT NOT NULL, finished_at TEXT,
    total_images INTEGER NOT NULL, processed_images INTEGER NOT NULL DEFAULT 0,
    failed_images INTEGER NOT NULL DEFAULT 0, rejected_images INTEGER NOT NULL DEFAULT 0, error_message TEXT
);
CREATE TABLE analysis_images (
    id TEXT PRIMARY KEY, analysis_id TEXT NOT NULL REFERENCES analysis_runs ON DELETE CASCADE,
    name TEXT NOT NULL, status TEXT NOT NULL, reason TEXT, camera TEXT, heading REAL,
    road_segment_id TEXT REFERENCES road_segments, location_confidence REAL,
    width INTEGER, height INTEGER, captured_at TEXT, image_quality REAL
);
CREATE INDEX analysis_images_run ON analysis_images(analysis_id);
CREATE TABLE detections (
    id TEXT PRIMARY KEY, image_id TEXT NOT NULL REFERENCES analysis_images ON DELETE CASCADE,
    class_name TEXT NOT NULL, confidence REAL NOT NULL CHECK (confidence BETWEEN 0 AND 1), bbox TEXT NOT NULL
);
CREATE INDEX detection_image ON detections(image_id);
CREATE TABLE analysis_segments (
    analysis_id TEXT NOT NULL REFERENCES analysis_runs ON DELETE CASCADE,
    segment_id TEXT NOT NULL REFERENCES road_segments, PRIMARY KEY (analysis_id, segment_id)
);
CREATE TABLE review_feedback (
    detection_id TEXT PRIMARY KEY REFERENCES detections ON DELETE CASCADE,
    review_status TEXT NOT NULL CHECK (review_status IN ('confirmed','false_positive')), reviewed_at TEXT NOT NULL
);

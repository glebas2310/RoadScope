ALTER TABLE analysis_runs ADD COLUMN source TEXT NOT NULL DEFAULT 'local';
ALTER TABLE analysis_runs ADD COLUMN stage_detail TEXT;
ALTER TABLE analysis_runs ADD COLUMN coverage_limited INTEGER NOT NULL DEFAULT 0;
ALTER TABLE analysis_images ADD COLUMN source_metadata TEXT;
ALTER TABLE analysis_images ADD COLUMN position_m REAL;

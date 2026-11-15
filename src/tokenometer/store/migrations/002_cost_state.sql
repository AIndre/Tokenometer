-- Schema 1 -> 2: the cost_state table itself is created by schema.sql. Existing files were read
-- before cost-state lines were parsed, so every file is read again once. Re-reading is safe:
-- usage rows merge on their uid, activity rows are ignored when already present.
UPDATE source_files SET size = NULL, mtime_ns = NULL, read_offset = 0;

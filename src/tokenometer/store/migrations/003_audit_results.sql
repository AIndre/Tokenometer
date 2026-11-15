-- Schema 2 -> 3: audit_results and session_models are created by schema.sql. audit.jsonl files are new
-- to source_files and are read in full anyway. Cowork transcripts are read once more so that
-- session_models knows the models of every session's own file (needed for background models).
UPDATE source_files SET size = NULL, mtime_ns = NULL, read_offset = 0 WHERE source = 'cowork_local';

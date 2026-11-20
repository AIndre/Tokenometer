-- Schema 5 -> 6: session_requests is created by schema.sql. Cowork transcripts are read once more so that
-- the table knows the answers of every session's own file (needed for hidden requests, §6.8.1, A6.3).
UPDATE source_files SET size = NULL, mtime_ns = NULL, read_offset = 0, tail_hash = NULL WHERE source = 'cowork_local';

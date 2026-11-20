-- Schema 6 -> 7: the compactions table is created by schema.sql. Transcripts were read before compact_boundary
-- lines were kept, so Claude Code and Cowork files are read once more (§6.1a, Frage 30). Re-reading is safe:
-- usage rows merge on their uid, activity rows are ignored when already present.
UPDATE source_files SET size = NULL, mtime_ns = NULL, read_offset = 0, tail_hash = NULL
WHERE source IN ('claude_code', 'cowork_local');

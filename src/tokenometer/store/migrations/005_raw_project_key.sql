-- Schema 4 -> 5 (S13, §3.3): usage.raw_project_key and source_files.tail_hash are added by Store.migrate()
-- (SQLite has no ADD COLUMN IF NOT EXISTS). Rows from older versions only know their already mapped project;
-- it becomes their raw key. New rows keep the key of their own cwd, so the mapping onto project roots no
-- longer depends on the order in which files were read.
UPDATE usage SET raw_project_key = project_key WHERE raw_project_key IS NULL;

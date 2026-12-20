-- 0019_drop_duplicate_activity_event_indexes.sql
-- Storage program S-008 (SDLC/DATABASE_STORAGE_AUDIT.md).
--
-- Migration 0017 pre-creates two indexes that the SQLAlchemy model
-- (models/activity.py, index=True columns) also creates via db.create_all(),
-- so every database carries each of them twice under two names:
--
--   ix_activity_event_sid          == ix_activity_event_session_sid  (session_sid)
--   ix_activity_event_bucket       == ix_activity_event_bucket_minute (bucket_minute)
--
-- Measured on the 2026-12-16 production snapshot with dbstat: 512 KB + 238 KB
-- of pure duplicate index pages, plus doubled write cost on the busiest
-- writer in the database.  Drop the migration-created names and keep the
-- model-generated ones, so a fresh bootstrap (create_all + migrations) and an
-- upgraded database converge on the same two indexes per column.
--
-- DROP INDEX is safe here: no data rows are touched, and the companion index
-- for each column remains in place (this is not one of the destructive
-- statements auto_migrate blocks).  Idempotent: IF NOT EXISTS guard.

DROP INDEX IF EXISTS ix_activity_event_sid;
DROP INDEX IF EXISTS ix_activity_event_bucket;

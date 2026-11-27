-- Usernames keep the capitalization they were registered with, but "Alice"
-- and "alice" count as the same name. Queries match with COLLATE NOCASE,
-- which this index also uses.
--
-- If two existing accounts differ only in case, creating the index fails and
-- nothing changes. Check before applying, on the preview database first
-- (add --config wrangler.preview-migrations.jsonc and use PREVIEW_DB), then
-- production:
--
--   npx wrangler d1 execute todo-webapp --remote --command "SELECT username FROM user WHERE username COLLATE NOCASE IN (SELECT username FROM user GROUP BY username COLLATE NOCASE HAVING COUNT(*) > 1)"
--
-- It lists groups of names that differ only in case. Rename all but one
-- account in each group (a group can have more than two), then apply the
-- migration. First check the new name is free in any capitalization; this
-- should list nothing:
--
--   npx wrangler d1 execute todo-webapp --remote --command "SELECT username FROM user WHERE username = 'alice2' COLLATE NOCASE"
--   npx wrangler d1 execute todo-webapp --remote --command "UPDATE user SET username = 'alice2' WHERE username = 'alice'"
--
-- Tell each renamed user their new login name: their old one now belongs to
-- the other account.
--
-- Locally, run the same SQL on todos.db (DB Browser for SQLite's "Execute
-- SQL" tab works), or delete todos.db to start fresh.

CREATE UNIQUE INDEX IF NOT EXISTS ix_user_username_nocase ON user (username COLLATE NOCASE);
DROP INDEX IF EXISTS ix_user_username;

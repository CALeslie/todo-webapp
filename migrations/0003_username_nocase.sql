-- Usernames keep the capitalization they were registered with, but "Alice"
-- and "alice" count as the same name. Queries match with COLLATE NOCASE,
-- which this index also uses.
--
-- If two existing accounts differ only in case, creating the index fails and
-- nothing changes; rename one of them first.

CREATE UNIQUE INDEX IF NOT EXISTS ix_user_username_nocase ON user (username COLLATE NOCASE);
DROP INDEX IF EXISTS ix_user_username;

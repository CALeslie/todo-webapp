-- Failed logins, for the rate limiter in src/ratelimit.py.
--
-- They're kept in the database, not in the server's memory, because a
-- Cloudflare Worker runs as many separate copies that share no memory and
-- can be stopped at any moment. Every copy sees this table.
--
-- Each failure adds two rows: one keyed by address + username, one by
-- address alone. Rows older than the limiter's window are deleted as new
-- failures come in, so the table stays small.

CREATE TABLE IF NOT EXISTS login_failure (
	key VARCHAR NOT NULL,
	failed_at FLOAT NOT NULL  -- seconds since 1970 (Unix time)
);

-- "This key's recent failures", which every login attempt looks up.
CREATE INDEX IF NOT EXISTS ix_login_failure_key ON login_failure (key, failed_at);
-- Finding the expired rows to delete.
CREATE INDEX IF NOT EXISTS ix_login_failure_failed_at ON login_failure (failed_at);

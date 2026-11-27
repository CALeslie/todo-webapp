-- The app's tables, as SQLModel created them before the move to D1.
--
-- On Cloudflare:  npx wrangler d1 migrations apply todo-webapp --remote
-- Locally the app applies this itself the first time it opens todos.db.
--
-- "IF NOT EXISTS" lets an existing todos.db (made by SQLModel) take this
-- file without losing anything. To change a table later, add a new file
-- such as 0002_add_tags.sql; never edit one that's already been applied.
--
-- No AUTOINCREMENT: SQLite may give a new row the id of a deleted one.
-- User.token_salt is what stops that from mattering for login tokens.

CREATE TABLE IF NOT EXISTS user (
	id INTEGER NOT NULL,
	username VARCHAR(50) NOT NULL,
	hashed_password VARCHAR NOT NULL,
	is_admin BOOLEAN NOT NULL DEFAULT 0,
	public_ban_until DATETIME,
	token_salt VARCHAR NOT NULL,
	PRIMARY KEY (id)
);

CREATE UNIQUE INDEX IF NOT EXISTS ix_user_username ON user (username);

CREATE TABLE IF NOT EXISTS todo (
	title VARCHAR(200) NOT NULL,
	description VARCHAR(2000),
	done BOOLEAN NOT NULL DEFAULT 0,
	latitude FLOAT,
	longitude FLOAT,
	due_at DATETIME,
	is_public BOOLEAN NOT NULL DEFAULT 0,
	id INTEGER NOT NULL,
	user_id INTEGER,
	position INTEGER NOT NULL DEFAULT 0,
	PRIMARY KEY (id),
	FOREIGN KEY(user_id) REFERENCES user (id)
);

CREATE INDEX IF NOT EXISTS ix_todo_user_id ON todo (user_id);

CREATE TABLE IF NOT EXISTS notice (
	id INTEGER NOT NULL,
	user_id INTEGER NOT NULL,
	pin_title VARCHAR NOT NULL,
	reason VARCHAR NOT NULL,
	ban_until DATETIME,
	created_at DATETIME NOT NULL,
	seen BOOLEAN NOT NULL DEFAULT 0,
	PRIMARY KEY (id),
	FOREIGN KEY(user_id) REFERENCES user (id)
);

CREATE INDEX IF NOT EXISTS ix_notice_user_id ON notice (user_id);

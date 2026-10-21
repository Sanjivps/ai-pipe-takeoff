-- Schema created by Base.metadata.create_all() at commit 0b08b31 (postgresql), before Alembic.
-- OCR_THREADS override for page workers; quiet-machine OCR timings
-- Generated from that commit's backend/app/models*.py and auth/models.py with a mock engine;
-- used by tests/test_migrations.py to check that such databases are adopted and upgraded.

CREATE TABLE projects (
	id VARCHAR(32) NOT NULL, 
	name VARCHAR(300) NOT NULL, 
	client VARCHAR(300), 
	notes TEXT, 
	settings JSON NOT NULL, 
	created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	PRIMARY KEY (id)
);

CREATE TABLE users (
	id VARCHAR(32) NOT NULL, 
	email VARCHAR(254) NOT NULL, 
	name VARCHAR(200) NOT NULL, 
	role VARCHAR(16) NOT NULL, 
	password_hash VARCHAR(255) NOT NULL, 
	active BOOLEAN NOT NULL, 
	must_change_password BOOLEAN NOT NULL, 
	failed_logins INTEGER NOT NULL, 
	locked_until TIMESTAMP WITHOUT TIME ZONE, 
	password_changed_at TIMESTAMP WITHOUT TIME ZONE, 
	created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	last_login_at TIMESTAMP WITHOUT TIME ZONE, 
	PRIMARY KEY (id)
);

CREATE UNIQUE INDEX ix_users_email ON users (email);

CREATE TABLE documents (
	id VARCHAR(32) NOT NULL, 
	project_id VARCHAR(32) NOT NULL, 
	filename VARCHAR(300) NOT NULL, 
	size_bytes INTEGER NOT NULL, 
	page_count INTEGER NOT NULL, 
	status VARCHAR(20) NOT NULL, 
	kind VARCHAR(10), 
	error TEXT, 
	sha256 VARCHAR(64), 
	created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	source_format VARCHAR(8) DEFAULT 'pdf' NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(project_id) REFERENCES projects (id) ON DELETE CASCADE
);

CREATE INDEX ix_documents_sha256 ON documents (sha256);

CREATE INDEX ix_documents_project_id ON documents (project_id);

CREATE TABLE audit_events (
	id SERIAL NOT NULL, 
	project_id VARCHAR(32), 
	sheet_id VARCHAR(32), 
	sheet_label VARCHAR(100), 
	entity_type VARCHAR(20) NOT NULL, 
	entity_id VARCHAR(64), 
	action VARCHAR(20) NOT NULL, 
	summary TEXT NOT NULL, 
	before JSON, 
	after JSON, 
	item_count INTEGER NOT NULL, 
	actor_id VARCHAR(64), 
	actor_name VARCHAR(200) NOT NULL, 
	created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(project_id) REFERENCES projects (id) ON DELETE CASCADE
);

CREATE INDEX ix_audit_events_sheet ON audit_events (sheet_id, id);

CREATE INDEX ix_audit_events_entity ON audit_events (entity_id);

CREATE INDEX ix_audit_events_project ON audit_events (project_id, id);

CREATE TABLE takeoff_approvals (
	id VARCHAR(32) NOT NULL, 
	project_id VARCHAR(32) NOT NULL, 
	approved_by_id VARCHAR(64), 
	approved_by_name VARCHAR(200) NOT NULL, 
	approved_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	note TEXT, 
	takeoff_hash VARCHAR(64) NOT NULL, 
	totals JSON NOT NULL, 
	withdrawn_at TIMESTAMP WITHOUT TIME ZONE, 
	withdrawn_by_name VARCHAR(200), 
	PRIMARY KEY (id), 
	FOREIGN KEY(project_id) REFERENCES projects (id) ON DELETE CASCADE
);

CREATE INDEX ix_takeoff_approvals_project ON takeoff_approvals (project_id, approved_at);

CREATE TABLE benchmarks (
	id VARCHAR(32) NOT NULL, 
	project_id VARCHAR(32) NOT NULL, 
	name VARCHAR(300) NOT NULL, 
	filename VARCHAR(300) NOT NULL, 
	stored_name VARCHAR(50) NOT NULL, 
	size_bytes INTEGER NOT NULL, 
	sha256 VARCHAR(64), 
	mapping JSON NOT NULL, 
	settings JSON NOT NULL, 
	lines JSON NOT NULL, 
	stats JSON NOT NULL, 
	warnings JSON NOT NULL, 
	created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(project_id) REFERENCES projects (id) ON DELETE CASCADE
);

CREATE INDEX ix_benchmarks_project_id ON benchmarks (project_id);

CREATE TABLE auth_sessions (
	id VARCHAR(64) NOT NULL, 
	user_id VARCHAR(32) NOT NULL, 
	created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	last_seen_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	expires_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	ip VARCHAR(64), 
	user_agent VARCHAR(300), 
	PRIMARY KEY (id), 
	FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE
);

CREATE INDEX ix_auth_sessions_user_id ON auth_sessions (user_id);

CREATE INDEX ix_auth_sessions_expires_at ON auth_sessions (expires_at);

CREATE TABLE sheets (
	id VARCHAR(32) NOT NULL, 
	project_id VARCHAR(32) NOT NULL, 
	document_id VARCHAR(32) NOT NULL, 
	page_index INTEGER NOT NULL, 
	sheet_number VARCHAR(50), 
	title VARCHAR(300), 
	discipline VARCHAR(20) NOT NULL, 
	sheet_type VARCHAR(20) NOT NULL, 
	width FLOAT NOT NULL, 
	height FLOAT NOT NULL, 
	rotation INTEGER NOT NULL, 
	image_path VARCHAR(300) NOT NULL, 
	thumb_path VARCHAR(300) NOT NULL, 
	image_dpi INTEGER NOT NULL, 
	has_vector BOOLEAN NOT NULL, 
	is_raster BOOLEAN NOT NULL, 
	status VARCHAR(20) NOT NULL, 
	included BOOLEAN NOT NULL, 
	reviewed BOOLEAN NOT NULL, 
	scale JSON NOT NULL, 
	views JSON NOT NULL, 
	warnings JSON NOT NULL, 
	style_stats JSON NOT NULL, 
	style_overrides JSON NOT NULL, 
	meta JSON NOT NULL, 
	created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(project_id) REFERENCES projects (id) ON DELETE CASCADE, 
	FOREIGN KEY(document_id) REFERENCES documents (id) ON DELETE CASCADE
);

CREATE INDEX ix_sheets_document_id ON sheets (document_id);

CREATE INDEX ix_sheets_project_id ON sheets (project_id);

CREATE INDEX ix_sheets_document_page ON sheets (document_id, page_index);

CREATE TABLE audit_event_items (
	event_id INTEGER NOT NULL, 
	entity_id VARCHAR(64) NOT NULL, 
	sheet_id VARCHAR(32), 
	kind VARCHAR(20) NOT NULL, 
	PRIMARY KEY (event_id, entity_id), 
	FOREIGN KEY(event_id) REFERENCES audit_events (id) ON DELETE CASCADE
);

CREATE INDEX ix_audit_event_items_sheet ON audit_event_items (sheet_id);

CREATE INDEX ix_audit_event_items_entity ON audit_event_items (entity_id);

CREATE TABLE pipes (
	id VARCHAR(32) NOT NULL, 
	sheet_id VARCHAR(32) NOT NULL, 
	points JSON NOT NULL, 
	system VARCHAR(20) NOT NULL, 
	size_in FLOAT, 
	existing BOOLEAN NOT NULL, 
	material VARCHAR(200), 
	length_ft FLOAT, 
	view_id INTEGER, 
	style VARCHAR(300), 
	confidence FLOAT NOT NULL, 
	source VARCHAR(10) NOT NULL, 
	status VARCHAR(10) NOT NULL, 
	notes TEXT, 
	meta JSON NOT NULL, 
	created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(sheet_id) REFERENCES sheets (id) ON DELETE CASCADE
);

CREATE INDEX ix_pipes_sheet_id ON pipes (sheet_id);

CREATE TABLE fittings (
	id VARCHAR(32) NOT NULL, 
	sheet_id VARCHAR(32) NOT NULL, 
	x FLOAT NOT NULL, 
	y FLOAT NOT NULL, 
	type VARCHAR(30) NOT NULL, 
	system VARCHAR(20) NOT NULL, 
	size_in FLOAT, 
	size2_in FLOAT, 
	angle FLOAT, 
	existing BOOLEAN DEFAULT '0' NOT NULL, 
	view_id INTEGER, 
	confidence FLOAT NOT NULL, 
	source VARCHAR(10) NOT NULL, 
	status VARCHAR(10) NOT NULL, 
	created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	meta JSON, 
	PRIMARY KEY (id), 
	FOREIGN KEY(sheet_id) REFERENCES sheets (id) ON DELETE CASCADE
);

CREATE INDEX ix_fittings_sheet_id ON fittings (sheet_id);

CREATE TABLE fixtures (
	id VARCHAR(32) NOT NULL, 
	sheet_id VARCHAR(32) NOT NULL, 
	bbox JSON NOT NULL, 
	type VARCHAR(40) NOT NULL, 
	tag VARCHAR(50), 
	system VARCHAR(20), 
	view_id INTEGER, 
	confidence FLOAT NOT NULL, 
	source VARCHAR(10) NOT NULL, 
	status VARCHAR(10) NOT NULL, 
	meta JSON NOT NULL, 
	created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(sheet_id) REFERENCES sheets (id) ON DELETE CASCADE
);

CREATE INDEX ix_fixtures_sheet_id ON fixtures (sheet_id);

CREATE TABLE jobs (
	id VARCHAR(32) NOT NULL, 
	project_id VARCHAR(32) NOT NULL, 
	document_id VARCHAR(32), 
	sheet_id VARCHAR(32), 
	kind VARCHAR(30) NOT NULL, 
	status VARCHAR(10) NOT NULL, 
	progress FLOAT NOT NULL, 
	message TEXT, 
	error TEXT, 
	params JSON NOT NULL, 
	created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	started_at TIMESTAMP WITHOUT TIME ZONE, 
	finished_at TIMESTAMP WITHOUT TIME ZONE, 
	PRIMARY KEY (id), 
	FOREIGN KEY(project_id) REFERENCES projects (id) ON DELETE CASCADE, 
	FOREIGN KEY(document_id) REFERENCES documents (id) ON DELETE SET NULL, 
	FOREIGN KEY(sheet_id) REFERENCES sheets (id) ON DELETE SET NULL
);

CREATE INDEX ix_jobs_project_id ON jobs (project_id);

CREATE INDEX ix_jobs_document_id ON jobs (document_id);

CREATE INDEX ix_jobs_project_status ON jobs (project_id, status);

CREATE INDEX ix_jobs_sheet_id ON jobs (sheet_id);

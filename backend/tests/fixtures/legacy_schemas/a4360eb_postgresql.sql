-- Schema created by Base.metadata.create_all() at commit a4360eb (postgresql), before Alembic.
-- Backend service: config, DB models, storage, jobs, REST API, orchestrator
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

CREATE TABLE documents (
	id VARCHAR(32) NOT NULL, 
	project_id VARCHAR(32) NOT NULL, 
	filename VARCHAR(300) NOT NULL, 
	size_bytes INTEGER NOT NULL, 
	page_count INTEGER NOT NULL, 
	status VARCHAR(20) NOT NULL, 
	kind VARCHAR(10), 
	error TEXT, 
	created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(project_id) REFERENCES projects (id) ON DELETE CASCADE
);

CREATE INDEX ix_documents_project_id ON documents (project_id);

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

CREATE INDEX ix_sheets_project_id ON sheets (project_id);

CREATE INDEX ix_sheets_document_id ON sheets (document_id);

CREATE INDEX ix_sheets_document_page ON sheets (document_id, page_index);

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
	view_id INTEGER, 
	confidence FLOAT NOT NULL, 
	source VARCHAR(10) NOT NULL, 
	status VARCHAR(10) NOT NULL, 
	created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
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

CREATE INDEX ix_jobs_project_status ON jobs (project_id, status);

CREATE INDEX ix_jobs_sheet_id ON jobs (sheet_id);

CREATE INDEX ix_jobs_project_id ON jobs (project_id);

CREATE INDEX ix_jobs_document_id ON jobs (document_id);

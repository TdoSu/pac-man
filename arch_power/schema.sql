PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS schema_version (version INTEGER PRIMARY KEY);
INSERT OR IGNORE INTO schema_version VALUES (1);
CREATE TABLE IF NOT EXISTS data_sources (
 id INTEGER PRIMARY KEY, kind TEXT NOT NULL, location TEXT NOT NULL,
 collected_at TEXT NOT NULL, metadata_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS collection_status (
 id INTEGER PRIMARY KEY, stage TEXT NOT NULL, started_at TEXT NOT NULL,
 finished_at TEXT, status TEXT NOT NULL, error TEXT, snapshot_id INTEGER
);
CREATE TABLE IF NOT EXISTS snapshots (
 id INTEGER PRIMARY KEY, collected_at TEXT NOT NULL, fingerprint TEXT NOT NULL,
 source_id INTEGER NOT NULL REFERENCES data_sources(id), metadata_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS snapshots_fingerprint ON snapshots(fingerprint);
CREATE TABLE IF NOT EXISTS packages (
 snapshot_id INTEGER NOT NULL REFERENCES snapshots(id), name TEXT NOT NULL,
 version TEXT NOT NULL, pkgbase TEXT, repository TEXT, origin TEXT NOT NULL,
 metadata_json TEXT NOT NULL, PRIMARY KEY(snapshot_id, name)
);
CREATE TABLE IF NOT EXISTS package_dependencies (
 id INTEGER PRIMARY KEY, snapshot_id INTEGER NOT NULL, package_name TEXT NOT NULL,
 kind TEXT NOT NULL CHECK(kind IN ('runtime','optional')), declaration TEXT NOT NULL,
 resolution TEXT NOT NULL, metadata_json TEXT NOT NULL,
 FOREIGN KEY(snapshot_id, package_name) REFERENCES packages(snapshot_id,name)
);
CREATE TABLE IF NOT EXISTS analysis_runs (
 id INTEGER PRIMARY KEY, snapshot_id INTEGER NOT NULL REFERENCES snapshots(id),
 analyzed_at TEXT NOT NULL, config_json TEXT NOT NULL, summary_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS package_metrics (
 analysis_id INTEGER NOT NULL REFERENCES analysis_runs(id), name TEXT NOT NULL,
 score REAL NOT NULL, metrics_json TEXT NOT NULL, PRIMARY KEY(analysis_id,name)
);
-- Reserved relationships for later phases. No people are inferred from packager strings.
CREATE TABLE IF NOT EXISTS projects (id INTEGER PRIMARY KEY, canonical_url TEXT UNIQUE, metadata_json TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS people (id INTEGER PRIMARY KEY, display_name TEXT, homepage TEXT);
CREATE TABLE IF NOT EXISTS person_aliases (
 id INTEGER PRIMARY KEY, person_id INTEGER NOT NULL REFERENCES people(id),
 namespace TEXT NOT NULL, value TEXT NOT NULL, source_id INTEGER REFERENCES data_sources(id),
 UNIQUE(namespace,value)
);
CREATE TABLE IF NOT EXISTS package_projects (
 snapshot_id INTEGER NOT NULL, package_name TEXT NOT NULL, project_id INTEGER NOT NULL REFERENCES projects(id),
 source_id INTEGER REFERENCES data_sources(id), PRIMARY KEY(snapshot_id,package_name,project_id),
 FOREIGN KEY(snapshot_id,package_name) REFERENCES packages(snapshot_id,name)
);
CREATE TABLE IF NOT EXISTS person_packages (
 snapshot_id INTEGER NOT NULL, package_name TEXT NOT NULL, person_id INTEGER NOT NULL REFERENCES people(id),
 role TEXT NOT NULL, source_id INTEGER REFERENCES data_sources(id), metadata_json TEXT NOT NULL,
 PRIMARY KEY(snapshot_id,package_name,person_id,role),
 FOREIGN KEY(snapshot_id,package_name) REFERENCES packages(snapshot_id,name)
);
CREATE TABLE IF NOT EXISTS person_projects (
 person_id INTEGER NOT NULL REFERENCES people(id), project_id INTEGER NOT NULL REFERENCES projects(id),
 role TEXT NOT NULL, source_id INTEGER NOT NULL REFERENCES data_sources(id),
 period_start TEXT, period_end TEXT, collected_at TEXT NOT NULL, metadata_json TEXT NOT NULL,
 PRIMARY KEY(person_id,project_id,role,source_id)
);
-- Additive people-collection schema. Existing Phase 1 snapshots remain valid.
CREATE TABLE IF NOT EXISTS http_cache (
 url TEXT PRIMARY KEY, source_id INTEGER NOT NULL REFERENCES data_sources(id),
 body BLOB NOT NULL, headers_json TEXT NOT NULL, validated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS network_requests (
 id INTEGER PRIMARY KEY, url TEXT NOT NULL, attempted_at TEXT NOT NULL,
 status INTEGER, error TEXT
);
CREATE TABLE IF NOT EXISTS remote_packages (
 snapshot_id INTEGER NOT NULL, package_name TEXT NOT NULL,
 source_id INTEGER NOT NULL REFERENCES data_sources(id), metadata_json TEXT NOT NULL,
 PRIMARY KEY(snapshot_id,package_name),
 FOREIGN KEY(snapshot_id,package_name) REFERENCES packages(snapshot_id,name)
);
CREATE TABLE IF NOT EXISTS upstream_collections (
 project_id INTEGER PRIMARY KEY REFERENCES projects(id), source_id INTEGER REFERENCES data_sources(id),
 collected_at TEXT NOT NULL, complete INTEGER NOT NULL,
 metadata_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS contributor_analyses (
 analysis_id INTEGER PRIMARY KEY REFERENCES analysis_runs(id), payload_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS contributions (
 id INTEGER PRIMARY KEY, person_id INTEGER REFERENCES people(id), project_id INTEGER REFERENCES projects(id),
 package_snapshot_id INTEGER, package_name TEXT, role TEXT NOT NULL, commit_count INTEGER,
 first_contribution TEXT, last_contribution TEXT, period_start TEXT, period_end TEXT,
 source_id INTEGER NOT NULL REFERENCES data_sources(id), collected_at TEXT NOT NULL,
 completeness TEXT NOT NULL, metadata_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS project_aliases (
 alias_url TEXT PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id), source_id INTEGER REFERENCES data_sources(id)
);
CREATE TABLE IF NOT EXISTS identity_mappings (
 id INTEGER PRIMARY KEY, alias_namespace TEXT NOT NULL, alias_value TEXT NOT NULL,
 canonical_namespace TEXT NOT NULL, canonical_value TEXT NOT NULL,
 source_id INTEGER NOT NULL REFERENCES data_sources(id), active INTEGER NOT NULL DEFAULT 1,
 created_at TEXT NOT NULL, revoked_at TEXT
);
CREATE TABLE IF NOT EXISTS excluded_accounts (
 id INTEGER PRIMARY KEY, project_id INTEGER REFERENCES projects(id), identity TEXT NOT NULL,
 reason TEXT NOT NULL, source_id INTEGER REFERENCES data_sources(id), collected_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS project_discovery (
 snapshot_id INTEGER NOT NULL REFERENCES snapshots(id), package_name TEXT NOT NULL,
 project_id INTEGER REFERENCES projects(id), status TEXT NOT NULL, reason TEXT NOT NULL,
 metadata_json TEXT NOT NULL, PRIMARY KEY(snapshot_id,package_name)
);
CREATE TABLE IF NOT EXISTS raw_documents (
 source_id INTEGER PRIMARY KEY REFERENCES data_sources(id), body BLOB NOT NULL, headers_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS packaging_records (
 snapshot_id INTEGER NOT NULL REFERENCES snapshots(id), pkgbase TEXT NOT NULL,
 source_id INTEGER NOT NULL REFERENCES data_sources(id), metadata_json TEXT NOT NULL,
 PRIMARY KEY(snapshot_id,pkgbase)
);
CREATE TABLE IF NOT EXISTS project_attempts (
 id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id), attempted_at TEXT NOT NULL,
 status TEXT NOT NULL, error TEXT
);
INSERT OR IGNORE INTO schema_version VALUES(2);
CREATE TABLE IF NOT EXISTS avatar_candidates (
 person_id INTEGER PRIMARY KEY REFERENCES people(id), url TEXT NOT NULL,
 source_id INTEGER NOT NULL REFERENCES data_sources(id)
);
CREATE TABLE IF NOT EXISTS person_avatars (
 person_id INTEGER PRIMARY KEY REFERENCES people(id), url TEXT NOT NULL,
 source_id INTEGER NOT NULL REFERENCES data_sources(id), mime_type TEXT NOT NULL,
 image_bytes BLOB NOT NULL, collected_at TEXT NOT NULL
);
-- Layered attribution: actor identity is separate from a project's full importance.
CREATE TABLE IF NOT EXISTS contribution_entities (
 id INTEGER PRIMARY KEY, entity_type TEXT NOT NULL CHECK(entity_type IN ('Person','Collective','Organization','Unknown')),
 stable_key TEXT NOT NULL UNIQUE, display_name TEXT NOT NULL, homepage TEXT,
 person_id INTEGER REFERENCES people(id), metadata_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS entity_projects (
 id INTEGER PRIMARY KEY, entity_id INTEGER NOT NULL REFERENCES contribution_entities(id),
 project_id INTEGER NOT NULL REFERENCES projects(id), role TEXT NOT NULL,
 source_id INTEGER NOT NULL REFERENCES data_sources(id), collected_at TEXT NOT NULL,
 origin TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1, metadata_json TEXT NOT NULL,
 UNIQUE(entity_id,project_id,role,source_id,origin)
);
CREATE TABLE IF NOT EXISTS organization_allocations (
 id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id),
 entity_id INTEGER NOT NULL REFERENCES contribution_entities(id), contribution_key TEXT NOT NULL,
 project_share REAL NOT NULL CHECK(project_share>=0 AND project_share<=1),
 basis TEXT NOT NULL, evidence_url TEXT NOT NULL, source_id INTEGER NOT NULL REFERENCES data_sources(id),
 created_at TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1, metadata_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS entity_allocations (
 id INTEGER PRIMARY KEY, analysis_id INTEGER NOT NULL REFERENCES analysis_runs(id),
 strategy TEXT NOT NULL, category TEXT NOT NULL CHECK(category IN ('person','organization','project_residual','package_residual','unknown')),
 entity_id INTEGER REFERENCES contribution_entities(id), project_id INTEGER REFERENCES projects(id),
 package_name TEXT, share REAL NOT NULL, metrics_json TEXT NOT NULL, evidence_json TEXT NOT NULL
);
INSERT OR IGNORE INTO schema_version VALUES(3);

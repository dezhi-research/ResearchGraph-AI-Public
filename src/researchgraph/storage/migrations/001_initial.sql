CREATE TABLE papers (
    paper_pk INTEGER PRIMARY KEY,
    source TEXT NOT NULL,
    paper_id TEXT NOT NULL,
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL CHECK (last_seen_at >= first_seen_at),
    UNIQUE (source, paper_id)
);

CREATE TABLE paper_versions (
    version_id INTEGER PRIMARY KEY,
    paper_pk INTEGER NOT NULL REFERENCES papers,
    snapshot_key TEXT NOT NULL,
    version_no INTEGER CHECK (version_no > 0),
    content_hash TEXT NOT NULL,
    title TEXT,
    authors_json TEXT NOT NULL,
    abstract TEXT,
    published_at TEXT,
    updated_at TEXT,
    categories_json TEXT NOT NULL,
    doi TEXT,
    paper_url TEXT,
    pdf_url TEXT,
    fetched_at TEXT NOT NULL,
    UNIQUE (paper_pk, snapshot_key),
    UNIQUE (paper_pk, version_id)
);

CREATE TABLE collection_runs (
    run_id TEXT PRIMARY KEY NOT NULL,
    source TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    window_start TEXT NOT NULL,
    window_end TEXT NOT NULL CHECK (window_end > window_start),
    query_hash TEXT NOT NULL,
    config_json TEXT NOT NULL,
    config_hash TEXT NOT NULL,
    app_version TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'collecting' CHECK (status IN
        ('collecting','fetched','ranked','analyzed','reported','failed')),
    coverage TEXT NOT NULL DEFAULT 'pending' CHECK (coverage IN
        ('pending','complete','truncated','partial','failed')),
    ranker_version TEXT,
    diagnostics_json TEXT NOT NULL DEFAULT '{}',
    report_path TEXT
);

CREATE TABLE research_topics (
    run_id TEXT NOT NULL REFERENCES collection_runs,
    topic_key TEXT NOT NULL,
    name TEXT NOT NULL,
    weight REAL NOT NULL DEFAULT 1 CHECK (weight > 0),
    role TEXT NOT NULL DEFAULT 'core' CHECK (role IN ('core','auxiliary')),
    keywords_json TEXT NOT NULL,
    match_all_json TEXT NOT NULL DEFAULT '[]',
    PRIMARY KEY (run_id, topic_key)
);

CREATE TABLE paper_analyses (
    analysis_id INTEGER PRIMARY KEY,
    version_id INTEGER NOT NULL REFERENCES paper_versions,
    cache_key TEXT NOT NULL UNIQUE,
    provider TEXT NOT NULL,
    endpoint_id TEXT NOT NULL,
    model TEXT NOT NULL,
    language TEXT NOT NULL,
    prompt_version TEXT NOT NULL,
    schema_version TEXT NOT NULL,
    scope TEXT NOT NULL CHECK (scope = 'abstract_only'),
    result_json TEXT NOT NULL,
    usage_json TEXT,
    created_at TEXT NOT NULL,
    UNIQUE (version_id, analysis_id)
);

CREATE TABLE run_papers (
    run_id TEXT NOT NULL REFERENCES collection_runs,
    paper_pk INTEGER NOT NULL,
    version_id INTEGER NOT NULL,
    observed_at TEXT NOT NULL,
    discovery_kind TEXT NOT NULL CHECK (discovery_kind IN
        ('new','revised','seen','older','metadata_changed')),
    matched_by_json TEXT NOT NULL,
    analysis_state TEXT NOT NULL DEFAULT 'pending' CHECK (analysis_state IN
        ('pending','disabled','not_selected','no_abstract','cached','success',
         'budget_exhausted','failed')),
    analysis_id INTEGER,
    reason_code TEXT,
    PRIMARY KEY (run_id, paper_pk),
    FOREIGN KEY (paper_pk, version_id) REFERENCES paper_versions (paper_pk, version_id),
    FOREIGN KEY (version_id, analysis_id) REFERENCES paper_analyses (version_id, analysis_id),
    CHECK ((analysis_state IN ('success','cached')) = (analysis_id IS NOT NULL))
);

CREATE TABLE paper_scores (
    run_id TEXT NOT NULL,
    paper_pk INTEGER NOT NULL,
    score_units INTEGER NOT NULL CHECK (score_units >= 0),
    position INTEGER NOT NULL CHECK (position > 0),
    breakdown_json TEXT NOT NULL,
    PRIMARY KEY (run_id, paper_pk),
    FOREIGN KEY (run_id, paper_pk) REFERENCES run_papers (run_id, paper_pk),
    UNIQUE (run_id, position)
);

CREATE INDEX runs_by_query ON collection_runs (query_hash, coverage, started_at);
CREATE INDEX versions_by_paper ON paper_versions (paper_pk, version_no, fetched_at);
CREATE INDEX observations_by_version ON run_papers (version_id);

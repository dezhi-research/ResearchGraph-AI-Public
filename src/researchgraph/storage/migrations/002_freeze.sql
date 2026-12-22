-- A later source revision is a new row, never an edit to old evidence.
CREATE TRIGGER immutable_version BEFORE UPDATE ON paper_versions
BEGIN
    SELECT RAISE(ABORT, 'immutable paper version');
END;

CREATE TRIGGER immutable_run_inputs
BEFORE UPDATE OF run_id, source, started_at, window_start, window_end,
    query_hash, config_json, config_hash, app_version ON collection_runs
BEGIN
    SELECT RAISE(ABORT, 'immutable run inputs');
END;

CREATE TRIGGER immutable_topic BEFORE UPDATE ON research_topics
BEGIN
    SELECT RAISE(ABORT, 'immutable topic');
END;

-- Later analysis may annotate a member but cannot retarget it.
CREATE TRIGGER immutable_observation
BEFORE UPDATE OF run_id, paper_pk, version_id, observed_at, discovery_kind,
    matched_by_json ON run_papers
BEGIN
    SELECT RAISE(ABORT, 'immutable observation');
END;

CREATE TRIGGER closed_membership BEFORE INSERT ON run_papers
WHEN (SELECT status FROM collection_runs WHERE run_id = NEW.run_id) <> 'collecting'
BEGIN
    SELECT RAISE(ABORT, 'batch membership is frozen');
END;

CREATE TRIGGER immutable_membership BEFORE DELETE ON run_papers
BEGIN
    SELECT RAISE(ABORT, 'immutable observation');
END;

-- Guard history even when a writer accidentally uses INSERT OR REPLACE.
CREATE TRIGGER keep_version BEFORE DELETE ON paper_versions
BEGIN
    SELECT RAISE(ABORT, 'immutable paper version');
END;

CREATE TRIGGER keep_topic BEFORE DELETE ON research_topics
BEGIN
    SELECT RAISE(ABORT, 'immutable topic');
END;

CREATE TRIGGER keep_run BEFORE DELETE ON collection_runs
BEGIN
    SELECT RAISE(ABORT, 'immutable run inputs');
END;

CREATE TRIGGER fixed_identity
BEFORE UPDATE OF paper_pk, source, paper_id, first_seen_at ON papers
WHEN NEW.paper_pk <> OLD.paper_pk OR NEW.source <> OLD.source
    OR NEW.paper_id <> OLD.paper_id OR NEW.first_seen_at <> OLD.first_seen_at
BEGIN
    SELECT RAISE(ABORT, 'immutable paper identity');
END;

CREATE TRIGGER no_reopen BEFORE UPDATE OF status ON collection_runs
WHEN OLD.status <> 'collecting' AND NEW.status = 'collecting'
BEGIN
    SELECT RAISE(ABORT, 'batch membership is frozen');
END;

CREATE TRIGGER closed_topics BEFORE INSERT ON research_topics
WHEN (SELECT status FROM collection_runs WHERE run_id = NEW.run_id) <> 'collecting'
BEGIN
    SELECT RAISE(ABORT, 'batch topics are frozen');
END;

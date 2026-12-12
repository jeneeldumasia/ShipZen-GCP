-- 0018: remember a push that arrived while the project was already deploying.
--
-- Only one production deployment can be in flight per project, so a push made
-- during a build used to be dropped: the newer commit was never deployed until
-- the next push. Now the latest such push waits here (one row per project,
-- newest wins) and the API starts it once the current deployment finishes.
CREATE TABLE IF NOT EXISTS pending_pushes (
    project_id     VARCHAR(255) PRIMARY KEY REFERENCES projects(id) ON DELETE CASCADE,
    repo_url       TEXT NOT NULL,
    branch         VARCHAR(255) NOT NULL,
    commit_sha     VARCHAR(40),
    commit_message TEXT,
    commit_author  VARCHAR(255),
    commit_url     TEXT,
    received_at    TIMESTAMP NOT NULL DEFAULT NOW()
);

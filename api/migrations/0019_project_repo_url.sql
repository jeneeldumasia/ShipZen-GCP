-- 0019: give every bound project its repository URL.
--
-- Projects created in the UI have no repo_url; the first GitHub deploy bound them
-- by repository id (github_repo_id, github_repo_full_name) but left the URL empty.
-- Pull-request previews build from projects.repo_url, so they failed for those
-- projects. New bindings now record the URL; this fills it in for existing ones.
UPDATE projects
SET repo_url = 'https://github.com/' || github_repo_full_name
WHERE repo_url IS NULL AND github_repo_full_name IS NOT NULL;

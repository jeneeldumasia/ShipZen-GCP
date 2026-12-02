-- 0017: audit_logs.project_id no longer says ON DELETE SET NULL.
--
-- SET NULL meant that hard-deleting a project would try to UPDATE its audit rows,
-- which the append-only trigger (0001) rejects, so the delete failed with a
-- confusing "audit_logs is append-only: UPDATE" error. Projects are only ever
-- soft-deleted (deleted_at), so the rule is now explicit: a project that has
-- audit history can't be hard-deleted at all (plain foreign key, NO ACTION).
DO $$
DECLARE
    fk_name text;
BEGIN
    SELECT con.conname INTO fk_name
    FROM pg_constraint con
    JOIN pg_attribute att ON att.attrelid = con.conrelid AND att.attnum = ANY (con.conkey)
    WHERE con.conrelid = 'audit_logs'::regclass AND con.contype = 'f' AND att.attname = 'project_id'
    LIMIT 1;
    IF fk_name IS NOT NULL THEN
        EXECUTE format('ALTER TABLE audit_logs DROP CONSTRAINT %I', fk_name);
    END IF;
END $$;

ALTER TABLE audit_logs
    ADD CONSTRAINT audit_logs_project_id_fkey
    FOREIGN KEY (project_id) REFERENCES projects(id);

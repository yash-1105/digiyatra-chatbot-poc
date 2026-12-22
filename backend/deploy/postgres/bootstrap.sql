-- One-time least-privilege PostgreSQL bootstrap for a SELF-HOSTED deployment (docs/VAPT_REPORT.md, VAPT-04).
-- Run as a database administrator on a NEW, empty database. Never run against the existing production database
-- without a separately approved change, a fresh verified backup and a rollback plan.
--
--   psql -v db=digiyatra -v migrator=dy_migrator -v runtime=dy_runtime -v sync=dy_sync -f bootstrap.sql
--   then set each password interactively (never on the command line, never in Git):
--   psql -c '\password dy_migrator'   (and dy_runtime, dy_sync)
--
-- Afterwards: MIGRATION_DATABASE_URL (dy_migrator), DB_RUNTIME_ROLE=dy_runtime, DB_SYNC_ROLE=dy_sync and run
-- `python -m app.cli db-upgrade`: Alembic runs as the owner and app/db/privileges.py grants the narrow rights.
-- The API's DATABASE_URL uses dy_runtime; the sync job's DATABASE_URL uses dy_sync.
\set ON_ERROR_STOP on

SELECT format('CREATE ROLE %I LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 5', :'migrator')
 WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'migrator') \gexec
SELECT format('CREATE ROLE %I LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 20', :'runtime')
 WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'runtime') \gexec
SELECT format('CREATE ROLE %I LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 5', :'sync')
 WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'sync') \gexec

-- The database and its public schema belong to the migration role; nobody else may create objects.
SELECT format('CREATE DATABASE %I OWNER %I ENCODING ''UTF8'' TEMPLATE template0', :'db', :'migrator')
 WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = :'db') \gexec
SELECT format('REVOKE ALL ON DATABASE %I FROM PUBLIC', :'db') \gexec
SELECT format('GRANT CONNECT ON DATABASE %I TO %I, %I', :'db', :'runtime', :'sync') \gexec
SELECT format('GRANT CONNECT, TEMPORARY ON DATABASE %I TO %I', :'db', :'migrator') \gexec

-- Dedicated cluster only (-v harden_cluster=1): application roles cannot open the maintenance databases.
-- Leave it out on a cluster shared with other applications and ask its DBA instead.
\if :{?harden_cluster}
REVOKE CONNECT ON DATABASE postgres FROM PUBLIC;
REVOKE CONNECT ON DATABASE template1 FROM PUBLIC;
\endif

\connect :db
SELECT format('ALTER SCHEMA public OWNER TO %I', :'migrator') \gexec
REVOKE ALL ON SCHEMA public FROM PUBLIC;
SELECT format('GRANT USAGE ON SCHEMA public TO %I, %I', :'runtime', :'sync') \gexec

-- Bounded statements for the API role (mitigates expensive queries if the role were ever misused).
SELECT format('ALTER ROLE %I IN DATABASE %I SET statement_timeout = ''15s''', :'runtime', :'db') \gexec
SELECT format('ALTER ROLE %I IN DATABASE %I SET idle_in_transaction_session_timeout = ''60s''', :'runtime', :'db') \gexec
SELECT format('ALTER ROLE %I IN DATABASE %I SET statement_timeout = ''120s''', :'sync', :'db') \gexec

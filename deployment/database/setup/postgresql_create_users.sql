-- Parley on PostgreSQL 13+: database, schema owner and application user. Run once, as a superuser, with psql:
--   psql -v owner_password='…' -v app_password='…' -f postgresql_create_users.sql
-- Then run the install SQL as parley_owner, then postgresql_grants_app_user.sql (in ../sql/postgresql).
-- Parley signs in as parley_app with UT_DB_SCHEMA=parley_owner and UT_DB_AUTO_UPGRADE=off.
-- Prefer a single user? Use only parley_owner and leave UT_DB_SCHEMA empty.

CREATE ROLE parley_owner LOGIN PASSWORD :'owner_password';
CREATE ROLE parley_app   LOGIN PASSWORD :'app_password';
CREATE DATABASE parley OWNER parley_owner ENCODING 'UTF8';
\connect parley
CREATE SCHEMA parley_owner AUTHORIZATION parley_owner;
GRANT USAGE ON SCHEMA parley_owner TO parley_app;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;

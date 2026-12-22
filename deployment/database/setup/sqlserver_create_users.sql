-- Parley on Microsoft SQL Server 2019 or later: the database and its users. Run once, as a DBA, before installing.
--
--   sqlcmd -S <server> -U <dba> -v owner_password="..." app_password="..." -i sqlserver_create_users.sql
--
-- Creates:
--   the database PARLEY with a UTF-8, case-sensitive collation. Parley's text columns are VARCHAR, so the
--     database must store UTF-8 (names in any script), and keys must compare case-sensitively, as on
--     PostgreSQL and Oracle. Parley refuses to start on a database with another collation.
--   parley_owner  owns the schema "parley": runs the install and upgrade SQL (creates tables, indexes)
--   parley_app    what Parley connects as: reads and writes the tables, nothing else
--                 (grant it with sql/sqlserver/grants_app_user.sql after every install or upgrade)
-- Change the names to your own conventions if you like; keep them in step with UT_DATABASE_URL.
-- The passwords come from sqlcmd variables: never write them in this file. Store them in your secret
-- store, and give Parley the application user's connection only.

CREATE DATABASE parley COLLATE Latin1_General_100_CS_AS_SC_UTF8;
GO

CREATE LOGIN parley_owner WITH PASSWORD = '$(owner_password)', CHECK_POLICY = ON, DEFAULT_DATABASE = parley;
CREATE LOGIN parley_app   WITH PASSWORD = '$(app_password)',   CHECK_POLICY = ON, DEFAULT_DATABASE = parley;
GO

USE parley;
GO

CREATE USER parley_owner FOR LOGIN parley_owner;
GO
CREATE SCHEMA parley AUTHORIZATION parley_owner;
GO
ALTER USER parley_owner WITH DEFAULT_SCHEMA = parley;
GRANT CREATE TABLE TO parley_owner;
GO

CREATE USER parley_app FOR LOGIN parley_app WITH DEFAULT_SCHEMA = parley;
-- Parley takes named locks with sp_getapplock: allowed for every user of the database, nothing to grant.
GO

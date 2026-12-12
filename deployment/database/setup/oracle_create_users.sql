-- Parley on Oracle Database 19c+: schema owner and application user. Run once, as a DBA, in SQL*Plus or SQLcl
-- connected to the pluggable database (PDB). You are asked for the passwords and the tablespace.
-- Then run the install SQL as PARLEY_OWNER, then oracle_grants_app_user.sql (in ../sql/oracle).
-- Parley signs in as PARLEY_APP with UT_DB_SCHEMA=PARLEY_OWNER and UT_DB_AUTO_UPGRADE=off.
-- Prefer a single user? Use only PARLEY_OWNER and leave UT_DB_SCHEMA empty.
-- The database character set should be AL32UTF8 (Unicode); names and addresses in any language.

ACCEPT owner_password CHAR PROMPT 'Password for PARLEY_OWNER: ' HIDE
ACCEPT app_password   CHAR PROMPT 'Password for PARLEY_APP: ' HIDE
ACCEPT tbs            CHAR DEFAULT 'USERS' PROMPT 'Tablespace [USERS]: '

CREATE USER parley_owner IDENTIFIED BY "&owner_password" DEFAULT TABLESPACE &tbs QUOTA UNLIMITED ON &tbs;
-- identity columns need CREATE SEQUENCE
GRANT CREATE SESSION, CREATE TABLE, CREATE SEQUENCE TO parley_owner;

CREATE USER parley_app IDENTIFIED BY "&app_password" DEFAULT TABLESPACE &tbs QUOTA 0 ON &tbs;
GRANT CREATE SESSION TO parley_app;

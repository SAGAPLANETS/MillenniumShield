-- Only executed on an empty PostgreSQL volume by the official image.
\set ON_ERROR_STOP on
\getenv app_password MS_DB_PASSWORD
\getenv app_role MS_DB_ROLE
\getenv app_database POSTGRES_DB
CREATE ROLE :"app_role" LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD :'app_password';
GRANT CONNECT ON DATABASE :"app_database" TO :"app_role";
GRANT USAGE, CREATE ON SCHEMA public TO :"app_role";

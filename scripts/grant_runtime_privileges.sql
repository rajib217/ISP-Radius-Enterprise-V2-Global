\set ON_ERROR_STOP on

\if :{?app_role}
\else
  \echo 'ERROR: pass -v app_role=isp_radius_app'
  \quit 2
\endif
\if :{?migration_role}
\else
  \echo 'ERROR: pass -v migration_role=isp_radius_migrator'
  \quit 2
\endif

SELECT current_database() AS database_name \gset

GRANT CONNECT ON DATABASE :"database_name" TO :"app_role";
GRANT USAGE ON SCHEMA public TO :"app_role";

-- The API uses parameterized, tenant-scoped repository queries. It must not
-- own schema objects or receive CREATE, SUPERUSER, BYPASSRLS or role-admin rights.
GRANT SELECT, INSERT, UPDATE, DELETE
    ON ALL TABLES IN SCHEMA public TO :"app_role";
GRANT USAGE, SELECT, UPDATE
    ON ALL SEQUENCES IN SCHEMA public TO :"app_role";
GRANT USAGE
    ON ALL TYPES IN SCHEMA public TO :"app_role";
GRANT EXECUTE
    ON ALL FUNCTIONS IN SCHEMA public TO :"app_role";

-- Migration bookkeeping is private to the schema-migration role.
REVOKE ALL ON TABLE isp_radius_schema_migrations FROM :"app_role";

-- Future schema objects created by the migration role inherit the same
-- runtime grants. Run this file while connected as the migration role.
ALTER DEFAULT PRIVILEGES FOR ROLE :"migration_role" IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO :"app_role";
ALTER DEFAULT PRIVILEGES FOR ROLE :"migration_role" IN SCHEMA public
    GRANT USAGE, SELECT, UPDATE ON SEQUENCES TO :"app_role";
ALTER DEFAULT PRIVILEGES FOR ROLE :"migration_role" IN SCHEMA public
    GRANT USAGE ON TYPES TO :"app_role";
ALTER DEFAULT PRIVILEGES FOR ROLE :"migration_role" IN SCHEMA public
    GRANT EXECUTE ON FUNCTIONS TO :"app_role";

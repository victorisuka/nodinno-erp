-- Développement uniquement : crée (ou remet à neuf) les deux comptes de l'application et leur
-- donne une base existante. Usage, avec la base de votre choix :
--   psql -h 127.0.0.1 -p 5432 -U postgres -v ON_ERROR_STOP=1 -v base=nodinno_erp_db -f infra/postgres/roles.sql
-- Ni l'un ni l'autre compte n'est superutilisateur ou BYPASSRLS (EN-SEC-01).
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'nodinno_owner') THEN
    ALTER ROLE nodinno_owner WITH LOGIN PASSWORD 'nodinno_owner_dev' CREATEDB NOSUPERUSER NOBYPASSRLS;
  ELSE
    CREATE ROLE nodinno_owner LOGIN PASSWORD 'nodinno_owner_dev' CREATEDB NOSUPERUSER NOBYPASSRLS;
  END IF;
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'nodinno_app') THEN
    ALTER ROLE nodinno_app WITH LOGIN PASSWORD 'nodinno_dev' NOSUPERUSER NOBYPASSRLS;
  ELSE
    CREATE ROLE nodinno_app LOGIN PASSWORD 'nodinno_dev' NOSUPERUSER NOBYPASSRLS;
  END IF;
END $$;
GRANT nodinno_app TO nodinno_owner WITH INHERIT FALSE, SET TRUE;
ALTER DATABASE :"base" OWNER TO nodinno_owner;
SELECT rolname, rolcanlogin, rolsuper, rolbypassrls FROM pg_roles WHERE rolname LIKE 'nodinno%';

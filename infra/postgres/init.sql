-- Développement uniquement. Ni l'un ni l'autre n'est superutilisateur ou BYPASSRLS (EN-SEC-01).
-- nodinno_owner possède les tables et exécute les migrations (CREATEDB sert à la base de test).
-- nodinno_app est le compte de l'application : il lit et écrit, sans rien posséder.
CREATE ROLE nodinno_owner LOGIN PASSWORD 'nodinno_owner_dev' CREATEDB NOSUPERUSER NOBYPASSRLS;
CREATE ROLE nodinno_app LOGIN PASSWORD 'nodinno_dev' NOSUPERUSER NOBYPASSRLS;
-- Permet aux tests de prendre l'identité de l'application, sans hériter de ses droits.
GRANT nodinno_app TO nodinno_owner WITH INHERIT FALSE, SET TRUE;
CREATE DATABASE nodinno_erp_db OWNER nodinno_owner;

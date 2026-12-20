-- Rôle applicatif de développement : ni superutilisateur ni BYPASSRLS (EN-SEC-01).
-- CREATEDB sert uniquement à créer la base de test.
CREATE ROLE nodinno_app LOGIN PASSWORD 'nodinno_dev' CREATEDB NOSUPERUSER NOBYPASSRLS;
CREATE DATABASE nodinno OWNER nodinno_app;

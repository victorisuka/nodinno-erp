"""Vérifie qu'une sauvegarde se restaure sur une base vierge (critère de recette 15.2).

1. pg_dump de la base source (format personnalisé, compressé) ;
2. création d'une base vide et pg_restore dedans ;
3. comparaison, table par table, du nombre de lignes ;
4. suppression de la base de vérification (sauf --garder).

Les rôles nodinno_owner et nodinno_app doivent exister sur le serveur cible : sur un serveur
neuf, exécuter d'abord infra/postgres/init.sql. Le compte utilisé doit pouvoir créer une base
et lire toutes les lignes (propriétaire ou superutilisateur : la RLS ne s'applique pas à eux).

    py -3.15 infra/backup/verifier_sauvegarde.py --base nodinno --port 5432 --utilisateur postgres
"""

import argparse
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path


def run(tool, *args, bindir, env):
    command = [str(Path(bindir) / tool) if bindir else tool, *args]
    # Outils PostgreSQL lancés par l'exploitant, sans shell ni entrée extérieure.
    return subprocess.run(command, check=True, capture_output=True, text=True, env=env).stdout  # noqa: S603


def counts(database, common, bindir, env):
    tables = run(
        "psql",
        *common,
        "-d",
        database,
        "-At",
        "-c",
        "SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY 1",
        bindir=bindir,
        env=env,
    ).split()
    result = {}
    for table in tables:
        result[table] = int(
            run(
                "psql",
                *common,
                "-d",
                database,
                "-At",
                "-c",
                f'SELECT count(*) FROM "{table}"',  # noqa: S608 (noms lus dans pg_tables)
                bindir=bindir,
                env=env,
            ).strip()
        )
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base", required=True)
    parser.add_argument("--hote", default="127.0.0.1")
    parser.add_argument("--port", default="5432")
    parser.add_argument("--utilisateur", default="postgres")
    parser.add_argument("--bin", default="", help="dossier des outils PostgreSQL")
    parser.add_argument("--garder", action="store_true", help="garder la base restaurée")
    options = parser.parse_args()

    env = dict(os.environ)
    common = ["-h", options.hote, "-p", options.port, "-U", options.utilisateur]
    target = f"{options.base}_verif_{int(time.time())}"
    with tempfile.TemporaryDirectory() as folder:
        dump = Path(folder) / "sauvegarde.dump"
        started = time.monotonic()
        run("pg_dump", *common, "-Fc", "-f", str(dump), options.base, bindir=options.bin, env=env)
        size = dump.stat().st_size
        run("createdb", *common, "-O", "nodinno_owner", target, bindir=options.bin, env=env)
        try:
            run(
                "pg_restore",
                *common,
                "--exit-on-error",
                "-d",
                target,
                str(dump),
                bindir=options.bin,
                env=env,
            )
            elapsed = time.monotonic() - started
            source = counts(options.base, common, options.bin, env)
            restored = counts(target, common, options.bin, env)
        finally:
            if not options.garder:
                run("dropdb", *common, target, bindir=options.bin, env=env)

    differences = {
        t: (source.get(t), restored.get(t))
        for t in source | restored
        if source.get(t) != restored.get(t)
    }
    print(f"Sauvegarde : {size / 1024:.0f} Ko, sauvegarde et restauration en {elapsed:.1f} s")
    print(f"Tables : {len(source)}, lignes : {sum(source.values())}")
    if differences:
        print("ÉCHEC, tables différentes :", differences)
        return 1
    print(
        "Restauration identique à la source."
        + (f" Base gardée : {target}" if options.garder else "")
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())

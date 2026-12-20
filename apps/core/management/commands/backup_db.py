"""Sauvegarde locale de la base de données.

ATTENTION : cette commande n'est PAS la sauvegarde de production.

Elle écrit un fichier dans `BASE_DIR/backups`, donc dans la couche inscriptible
du conteneur applicatif en production Coolify. Comme
`docker-compose.coolify.yml` ne déclare aucun volume, ce fichier disparaît au
redéploiement suivant, et il reste de toute façon sur le même VPS que la base
qu'il est censé protéger. Le Dockerfile n'installe pas non plus
`postgresql-client` : `pg_dump` est absent de l'image de production.

La sauvegarde de production est assurée par les sauvegardes moteur de la
ressource PostgreSQL Coolify, avec copie chiffrée hors du VPS. Voir
`docs/SAUVEGARDE_RESTAURATION.md`.

Cette commande reste utile en local et en recette : dump rapide avant une
migration risquée, ou fabrication d'un dump de test pour
`deploy/restore_postgres_check.sh`.

Usage :
    python manage.py backup_db
    python manage.py backup_db --type manual
    python manage.py backup_db --output-dir /tmp/dumps
"""

import logging
import os
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

logger = logging.getLogger(__name__)

KEEP_LAST_BACKUPS = 30


class Command(BaseCommand):
    help = (
        "Sauvegarde locale de la base (PostgreSQL ou SQLite). "
        "N'est pas la sauvegarde de production : voir "
        "docs/SAUVEGARDE_RESTAURATION.md."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--type",
            default="automatic",
            choices=["automatic", "manual"],
        )
        parser.add_argument(
            "--output-dir",
            default=None,
            help="Répertoire de destination (défaut : BASE_DIR/backups).",
        )

    def handle(self, *args, **options):
        from apps.core.models import DatabaseBackup

        if options["output_dir"]:
            backup_dir = Path(options["output_dir"])
        else:
            backup_dir = Path(settings.BASE_DIR) / "backups"
        backup_dir.mkdir(parents=True, exist_ok=True)

        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        db_config = settings.DATABASES["default"]
        db_engine = db_config["ENGINE"]

        if "sqlite" in db_engine:
            filename = f"backup_{timestamp}.sqlite3"
            engine_name = "SQLite"
        else:
            filename = f"backup_{timestamp}.sql"
            engine_name = "PostgreSQL" if "postgresql" in db_engine else "MySQL"

        backup_path = backup_dir / filename

        record = DatabaseBackup.create_backup_record(
            filename=filename,
            file_path=str(backup_path),
            backup_type=options["type"],
            database_engine=engine_name,
        )

        try:
            self._dump(db_engine, db_config, backup_path)

            size = backup_path.stat().st_size
            if size == 0:
                raise RuntimeError("Fichier de sauvegarde vide")

            record.mark_as_success(file_size=size)
            size_mb = size / (1024 * 1024)
            self.stdout.write(
                self.style.SUCCESS(f"Backup créé : {filename} ({size_mb:.2f} MB)")
            )
            self.stdout.write(
                self.style.WARNING(
                    "Sauvegarde LOCALE uniquement. Elle ne remplace pas les "
                    "sauvegardes PostgreSQL de Coolify copiées hors du VPS."
                )
            )

            self._rotate(backup_dir)
            DatabaseBackup.cleanup_old_records(keep_count=KEEP_LAST_BACKUPS)

        except Exception as exc:
            record.mark_as_failed(error_message=str(exc))
            logger.error("Backup failed: %s", exc, exc_info=True)
            self._alert_admins(exc)
            # Sortie en échec : une sauvegarde qui échoue silencieusement avec un
            # code de retour 0 ferait apparaître une tâche planifiée comme
            # réussie indéfiniment, sans qu'aucun fichier ne soit produit.
            raise CommandError(f"Backup échoué : {exc}") from exc

    def _dump(self, db_engine, db_config, backup_path):
        """Écrit le dump, ou lève une exception."""
        if "sqlite" in db_engine:
            shutil.copy2(db_config["NAME"], backup_path)
            return

        if "postgresql" not in db_engine:
            raise RuntimeError(f"Moteur non supporté : {db_engine}")

        cmd = [
            "pg_dump",
            "--host",
            db_config.get("HOST") or "localhost",
            "--port",
            str(db_config.get("PORT") or 5432),
            "--username",
            db_config["USER"],
            "--dbname",
            db_config["NAME"],
            "--file",
            str(backup_path),
            "--no-password",
        ]
        env = os.environ.copy()
        env["PGPASSWORD"] = db_config["PASSWORD"]
        try:
            result = subprocess.run(cmd, env=env, capture_output=True, text=True)
        except FileNotFoundError as exc:
            # Cas réel de l'image de production : pg_dump n'est pas installé.
            raise RuntimeError(
                "pg_dump introuvable : le client PostgreSQL n'est pas installé "
                "dans cet environnement."
            ) from exc
        if result.returncode != 0:
            raise RuntimeError(f"pg_dump a échoué : {result.stderr.strip()}")

    def _rotate(self, backup_dir):
        """Ne garde que les KEEP_LAST_BACKUPS fichiers les plus récents."""
        backups = sorted(
            backup_dir.glob("backup_*"),
            key=lambda f: f.stat().st_mtime,
            reverse=True,
        )
        for old in backups[KEEP_LAST_BACKUPS:]:
            old.unlink()
            self.stdout.write(f"  Ancien backup supprimé : {old.name}")

    def _alert_admins(self, exc):
        try:
            from django.core.mail import mail_admins

            mail_admins(
                subject="[EEBC] Échec sauvegarde locale de la base",
                message=(
                    f"Erreur : {exc}\n"
                    f"Heure : {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"
                ),
                fail_silently=True,
            )
        except Exception:  # noqa: BLE001 - l'alerte ne doit pas masquer l'échec
            logger.warning("Alerte email d'échec de sauvegarde non envoyée")

"""Tests de la commande de sauvegarde locale et du schedule Celery.

Ces tests verrouillent deux constats de la revue des sauvegardes :

1. `backup_db` doit sortir en ERREUR quand le dump échoue. La version
   précédente écrivait le message sur stderr puis retournait normalement : une
   tâche planifiée qui l'appelait restait verte indéfiniment sans produire le
   moindre fichier.
2. Le schedule Celery ne doit plus contenir de tâche de sauvegarde. Les tâches
   historiques écrivaient dans le conteneur applicatif, qui n'a pas de volume :
   le dump disparaissait au redéploiement.

Voir docs/SAUVEGARDE_RESTAURATION.md.
"""

import subprocess
from pathlib import Path
from unittest import mock

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.core.management.commands.backup_db import Command
from apps.core.models import DatabaseBackup

pytestmark = pytest.mark.django_db


# =============================================================================
# Code de retour : l'échec doit être bruyant
# =============================================================================


def test_echec_de_dump_sort_en_erreur(tmp_path):
    """Un dump qui échoue doit lever CommandError (code de retour non nul)."""
    with mock.patch.object(Command, "_dump", side_effect=RuntimeError("boom")):
        with pytest.raises(CommandError, match="Backup échoué"):
            call_command("backup_db", "--output-dir", str(tmp_path))

    record = DatabaseBackup.objects.latest("created_at")
    assert record.status == DatabaseBackup.Status.FAILED
    assert "boom" in record.error_message


def test_fichier_vide_est_un_echec(tmp_path):
    """Un fichier de 0 octet ne doit jamais être enregistré comme réussi."""

    def _touch_empty(self, db_engine, db_config, backup_path):
        Path(backup_path).write_bytes(b"")

    with mock.patch.object(Command, "_dump", _touch_empty):
        with pytest.raises(CommandError, match="vide"):
            call_command("backup_db", "--output-dir", str(tmp_path))

    assert DatabaseBackup.objects.latest("created_at").status == (
        DatabaseBackup.Status.FAILED
    )


def test_dump_reussi_est_enregistre(tmp_path):
    """Chemin nominal : fichier écrit, enregistrement marqué réussi."""

    def _write(self, db_engine, db_config, backup_path):
        Path(backup_path).write_bytes(b"-- dump de test\n" * 64)

    with mock.patch.object(Command, "_dump", _write):
        call_command("backup_db", "--type", "manual", "--output-dir", str(tmp_path))

    record = DatabaseBackup.objects.latest("created_at")
    assert record.status == DatabaseBackup.Status.SUCCESS
    assert record.backup_type == "manual"
    assert record.file_size > 0
    assert Path(record.file_path).exists()


# =============================================================================
# pg_dump absent : le cas réel de l'image de production
# =============================================================================


def test_pg_dump_absent_est_signale_explicitement(tmp_path):
    """Le Dockerfile n'installe pas postgresql-client : le message doit le dire."""
    command = Command()
    db_config = {
        "HOST": "localhost",
        "PORT": 5432,
        "USER": "eebc_user",
        "NAME": "postgres",
        "PASSWORD": "secret",
    }

    with mock.patch.object(subprocess, "run", side_effect=FileNotFoundError()):
        with pytest.raises(RuntimeError, match="pg_dump introuvable"):
            command._dump(
                "django.db.backends.postgresql",
                db_config,
                tmp_path / "dump.sql",
            )


def test_pg_dump_en_erreur_remonte_stderr(tmp_path):
    """Un pg_dump qui renvoie un code non nul doit lever, pas être ignoré."""
    command = Command()
    db_config = {
        "HOST": "localhost",
        "PORT": 5432,
        "USER": "eebc_user",
        "NAME": "postgres",
        "PASSWORD": "secret",
    }
    echec = subprocess.CompletedProcess(
        args=[], returncode=1, stdout="", stderr="connection refused"
    )

    with mock.patch.object(subprocess, "run", return_value=echec):
        with pytest.raises(RuntimeError, match="connection refused"):
            command._dump(
                "django.db.backends.postgresql",
                db_config,
                tmp_path / "dump.sql",
            )


def test_moteur_non_supporte_est_refuse(tmp_path):
    with pytest.raises(RuntimeError, match="Moteur non supporté"):
        Command()._dump("django.db.backends.oracle", {}, tmp_path / "dump.sql")


# =============================================================================
# Rotation locale
# =============================================================================


def test_rotation_garde_les_30_plus_recents(tmp_path):
    """La rotation ne doit conserver que les 30 fichiers les plus récents."""
    for index in range(35):
        fichier = tmp_path / f"backup_2026010{index:02d}.sql"
        fichier.write_text("x")
        # Horodatage croissant pour rendre l'ordre déterministe.
        import os

        os.utime(fichier, (1700000000 + index, 1700000000 + index))

    command = Command()
    command.stdout = mock.MagicMock()
    command._rotate(tmp_path)

    restants = sorted(p.name for p in tmp_path.glob("backup_*"))
    assert len(restants) == 30
    # Les plus anciens (index 0 à 4) doivent avoir disparu.
    assert "backup_202601000.sql" not in restants
    assert "backup_202601034.sql" in restants


# =============================================================================
# Schedule Celery : plus aucune sauvegarde pilotée par l'application
# =============================================================================


def test_beat_schedule_sans_tache_de_sauvegarde():
    """Aucune tâche de sauvegarde ne doit revenir dans le schedule Celery.

    Une sauvegarde écrite par l'application atterrit dans le conteneur
    applicatif, sur le même VPS que la base, et disparaît au redéploiement.
    """
    from gestion_eebc.celery import app

    noms = set(app.conf.beat_schedule)
    assert "daily-database-backup" not in noms
    assert "cleanup-backup-directory" not in noms

    taches = {entree["task"] for entree in app.conf.beat_schedule.values()}
    assert "apps.core.tasks.backup_database_task" not in taches
    assert "apps.core.tasks.cleanup_backup_directory" not in taches

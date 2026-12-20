"""
Archive tous les médias référencés par la base (photos, pièces jointes, PDF).

La base ne stocke que des chemins : une base restaurée sans ses médias donne une
application aux photos et documents manquants. Cloudinary ou S3 assurent la
durabilité de leurs disques, pas une protection contre une suppression côté
EEBC ni contre la perte du compte. Cette commande produit donc une copie
indépendante, que ``deploy/backup_media.sh`` chiffre et envoie hors site.

Elle passe par le stockage Django configuré (Cloudinary, S3 ou disque) : elle
fonctionne quel que soit ``MEDIA_STORAGE_BACKEND``, sans clé d'API à part.

Usage :
    python manage.py export_media_archive --output /tmp/media.tar.gz
    python manage.py export_media_archive --output -   # flux sur stdout
    python manage.py export_media_archive --output - --strict
"""
import io
import json
import sys
import tarfile
import time

from django.apps import apps
from django.core.files.storage import default_storage
from django.core.management.base import BaseCommand, CommandError
from django.db import models
from django.utils import timezone


def referenced_media_names():
    """Chemins de tous les fichiers référencés par un FileField, sans doublon."""
    names = set()
    for model in apps.get_models():
        file_fields = [f.name for f in model._meta.get_fields() if isinstance(f, models.FileField)]
        if not file_fields:
            continue
        for row in model._default_manager.values_list(*file_fields):
            for value in row:
                if value:
                    names.add(str(value))
    return sorted(names)


class Command(BaseCommand):
    help = "Archive (tar.gz) tous les médias référencés par la base, avec un manifeste."

    def add_arguments(self, parser):
        parser.add_argument('--output', required=True, help='Fichier de sortie, ou - pour stdout.')
        parser.add_argument(
            '--strict', action='store_true',
            help='Code de retour non nul si un fichier référencé est illisible.',
        )

    def _log(self, message):
        # stdout peut porter l'archive elle-même : tout message part sur stderr.
        self.stderr.write(message)

    def handle(self, *args, **options):
        names = referenced_media_names()
        missing = []
        archived = 0
        total_bytes = 0
        started = time.monotonic()

        if options['output'] == '-':
            target = sys.stdout.buffer
            tar = tarfile.open(fileobj=target, mode='w|gz')
        else:
            tar = tarfile.open(options['output'], mode='w:gz')

        with tar:
            for name in names:
                try:
                    with default_storage.open(name, 'rb') as handle:
                        data = handle.read()
                except Exception as exc:  # fichier absent du stockage, réseau
                    missing.append({'name': name, 'error': exc.__class__.__name__})
                    continue
                info = tarfile.TarInfo(name=f'media/{name}')
                info.size = len(data)
                info.mtime = int(time.time())
                tar.addfile(info, io.BytesIO(data))
                archived += 1
                total_bytes += len(data)

            manifest = json.dumps({
                'generated_at': timezone.now().isoformat(),
                'storage': f'{default_storage.__class__.__module__}.{default_storage.__class__.__name__}',
                'referenced': len(names),
                'archived': archived,
                'bytes': total_bytes,
                'missing': missing,
            }, ensure_ascii=False, indent=2).encode('utf-8')
            info = tarfile.TarInfo(name='MANIFEST.json')
            info.size = len(manifest)
            info.mtime = int(time.time())
            tar.addfile(info, io.BytesIO(manifest))

        self._log(
            f'Médias : {archived}/{len(names)} archivés ({total_bytes / 1e6:.1f} Mo) '
            f'en {time.monotonic() - started:.0f} s ; {len(missing)} illisible(s).'
        )
        for item in missing[:20]:
            self._log(f'  illisible : {item["name"]} ({item["error"]})')

        if missing and options['strict']:
            raise CommandError(f'{len(missing)} média(s) référencé(s) illisible(s)')

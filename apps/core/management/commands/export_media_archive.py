"""
Archive tous les médias référencés par la base (photos, pièces jointes, PDF).

La base ne stocke que des chemins : une base restaurée sans ses médias donne une
application aux photos et documents manquants. Cloudinary ou S3 assurent la
durabilité de leurs disques, pas une protection contre une suppression côté
EEBC ni contre la perte du compte. Cette commande produit donc une copie
indépendante, que ``deploy/backup_media.sh`` chiffre et envoie hors site.

Chaque fichier est lu par le stockage de son propre champ (Cloudinary, S3 ou
disque) : les documents, rangés en ressources « raw » par ``document_storage``,
sont introuvables par le stockage par défaut. Elle fonctionne quel que soit
``MEDIA_STORAGE_BACKEND``, sans clé d'API à part.

Les fichiers de travail des imports Excel (``ImportLog.file_path``) sont hors
champ : ils sont écrits sur le disque du conteneur, lus une fois à l'import et
effacés à chaque redéploiement. Le manifeste les liste dans ``skipped``.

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


# Champs dont les fichiers ne sont pas des médias à conserver : (app, modèle, champ).
EXCLUDED_FIELDS = frozenset({
    ('imports', 'ImportLog', 'file_path'),
})


def referenced_media():
    """Fichiers référencés par un FileField : ``(chemin, stockage du champ)``, sans doublon.

    Renvoie aussi les chemins des champs exclus, pour le manifeste.
    """
    files = {}
    skipped = set()
    for model in apps.get_models():
        file_fields = [f for f in model._meta.get_fields() if isinstance(f, models.FileField)]
        for field in file_fields:
            key = (model._meta.app_label, model.__name__, field.name)
            values = model._default_manager.exclude(**{field.name: ''}).exclude(
                **{f'{field.name}__isnull': True}
            ).values_list(field.name, flat=True)
            for value in values:
                if key in EXCLUDED_FIELDS:
                    skipped.add(str(value))
                else:
                    files.setdefault(str(value), field.storage)
    return sorted(files.items()), sorted(skipped)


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
        files, skipped = referenced_media()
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
            for name, storage in files:
                try:
                    with storage.open(name, 'rb') as handle:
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
                'referenced': len(files),
                'archived': archived,
                'bytes': total_bytes,
                'missing': missing,
                'skipped': skipped,
            }, ensure_ascii=False, indent=2).encode('utf-8')
            info = tarfile.TarInfo(name='MANIFEST.json')
            info.size = len(manifest)
            info.mtime = int(time.time())
            tar.addfile(info, io.BytesIO(manifest))

        self._log(
            f'Médias : {archived}/{len(files)} archivés ({total_bytes / 1e6:.1f} Mo) '
            f'en {time.monotonic() - started:.0f} s ; {len(missing)} illisible(s) ; '
            f'{len(skipped)} fichier(s) de travail d\'import hors champ.'
        )
        for item in missing[:20]:
            self._log(f'  illisible : {item["name"]} ({item["error"]})')

        if missing and options['strict']:
            raise CommandError(f'{len(missing)} média(s) référencé(s) illisible(s)')

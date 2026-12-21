"""Sauvegarde des médias : l'archive contient chaque fichier référencé, et signale les absents."""
import json
import tarfile

import pytest
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.core.management import CommandError, call_command

from test_factories import UserFactory


@pytest.mark.django_db
def test_archive_contains_referenced_files_and_manifest(tmp_path):
    user = UserFactory()
    user.photo.save('portrait.png', ContentFile(b'\x89PNG fake image bytes'), save=True)
    output = tmp_path / 'media.tar.gz'

    call_command('export_media_archive', '--output', str(output))

    with tarfile.open(output) as tar:
        names = tar.getnames()
        assert f'media/{user.photo.name}' in names
        manifest = json.load(tar.extractfile('MANIFEST.json'))
        assert tar.extractfile(f'media/{user.photo.name}').read() == b'\x89PNG fake image bytes'
    assert manifest['archived'] >= 1
    assert manifest['missing'] == []


@pytest.mark.django_db
def test_missing_file_is_reported_and_strict_fails(tmp_path):
    user = UserFactory()
    user.photo.save('disparue.png', ContentFile(b'x'), save=True)
    default_storage.delete(user.photo.name)
    output = tmp_path / 'media.tar.gz'

    call_command('export_media_archive', '--output', str(output))
    with tarfile.open(output) as tar:
        manifest = json.load(tar.extractfile('MANIFEST.json'))
    assert [item['name'] for item in manifest['missing']] == [user.photo.name]

    with pytest.raises(CommandError):
        call_command('export_media_archive', '--output', str(output), '--strict')


@pytest.mark.django_db
def test_file_is_read_through_its_field_storage(tmp_path, monkeypatch):
    """Les documents vivent dans un stockage à part (Cloudinary « raw ») : le stockage
    par défaut ne les trouve pas. L'export doit passer par le stockage du champ."""
    from django.core.files.storage import InMemoryStorage

    from apps.accounts.models import User

    field_storage = InMemoryStorage()
    monkeypatch.setattr(User._meta.get_field('photo'), 'storage', field_storage)
    user = UserFactory()
    user.photo.save('ailleurs.png', ContentFile(b'stockage du champ'), save=True)
    assert not default_storage.exists(user.photo.name)
    output = tmp_path / 'media.tar.gz'

    call_command('export_media_archive', '--output', str(output), '--strict')

    with tarfile.open(output) as tar:
        assert tar.extractfile(f'media/{user.photo.name}').read() == b'stockage du champ'


@pytest.mark.django_db
def test_import_working_files_are_skipped_not_missing(tmp_path):
    """Les fichiers Excel d'import restent sur le disque éphémère du conteneur :
    leur disparition après un redéploiement ne doit pas faire échouer la sauvegarde."""
    from apps.imports.models import ImportLog

    ImportLog.objects.create(import_type='members', file_name='membres.xlsx', file_path='imports/membres.xlsx')
    output = tmp_path / 'media.tar.gz'

    call_command('export_media_archive', '--output', str(output), '--strict')

    with tarfile.open(output) as tar:
        manifest = json.load(tar.extractfile('MANIFEST.json'))
    assert manifest['skipped'] == ['imports/membres.xlsx']
    assert manifest['missing'] == []

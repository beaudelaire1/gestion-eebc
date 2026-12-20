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

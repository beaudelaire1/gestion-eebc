"""Import Excel : les données de santé de mineurs n'entrent qu'avec l'accord du responsable légal."""
import io

import pandas as pd
import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import transaction
from django.utils import timezone
from openpyxl import Workbook

from apps.bibleclub.models import Child
from apps.imports.models import ImportLog
from apps.imports.services import (
    ExcelImportService,
    export_children_to_excel,
    generate_template_excel,
)
from apps.young.models import YoungMember

pytestmark = pytest.mark.django_db

CHILD_MAPPING = {
    'prenom': 'first_name', 'nom': 'last_name', 'date_naissance': 'date_of_birth',
    'nom_pere': 'father_name', 'telephone_pere': 'father_phone',
    'allergies': 'allergies', 'notes_medicales': 'medical_notes',
}


def import_child(**overrides):
    data = {
        'prenom': 'Lina', 'nom': 'Sante', 'date_naissance': '01/01/2017',
        'nom_pere': 'Paul Sante', 'telephone_pere': '0694123456',
        'allergies': 'Arachides', 'notes_medicales': 'Asthme',
    }
    data.update(overrides)
    service = ExcelImportService(None)
    with transaction.atomic():
        service._process_child_row(pd.Series(data), CHILD_MAPPING, 2)
    return service, Child.objects.get(first_name='Lina', last_name='Sante')


def test_child_health_data_dropped_without_consent():
    service, child = import_child()
    assert child.allergies == '' and child.medical_notes == ''
    assert child.health_consent_at is None
    assert any('non importées' in w and 'accord_sante' in w for w in service.warnings)


def test_child_health_data_kept_with_dated_consent():
    service, child = import_child(accord_sante='Oui', accord_sante_par='Paul Sante (père)')
    assert child.allergies == 'Arachides' and child.medical_notes == 'Asthme'
    assert child.health_consent_at is not None
    assert child.health_consent_by == 'Paul Sante (père)'
    assert not any('non importées' in w for w in service.warnings)


def test_consent_without_author_is_refused():
    service, child = import_child(accord_sante='oui')
    assert child.allergies == ''
    assert any('accord_sante_par' in w for w in service.warnings)


def test_row_without_health_data_needs_no_consent():
    service, child = import_child(allergies=None, notes_medicales=None)
    assert child.health_consent_at is None
    assert service.warnings == []


def test_existing_consent_covers_an_update():
    Child.objects.create(
        first_name='Lina', last_name='Sante', date_of_birth='2017-01-01',
        father_name='Paul Sante', father_phone='0694123456',
        allergies='Pollen', health_consent_at=timezone.now(), health_consent_by='Paul Sante',
    )
    service, child = import_child(allergies='Pollen, arachides')
    assert child.allergies == 'Pollen, arachides'
    assert child.health_consent_by == 'Paul Sante'


def test_export_carries_consent_so_reimport_keeps_health_data():
    import_child(accord_sante='oui', accord_sante_par='Paul Sante')
    row = export_children_to_excel().iloc[0]
    assert row['accord_sante'] == 'oui' and row['accord_sante_par'] == 'Paul Sante'


def _run_young_import(admin_user, **overrides):
    values = {'prenom': 'Noa', 'nom': 'Sante', 'date_naissance': '15/06/2009', 'allergies': 'Lactose'}
    values.update(overrides)
    workbook = Workbook()
    workbook.active.append(list(values))
    workbook.active.append(list(values.values()))
    data = io.BytesIO()
    workbook.save(data)
    log = ImportLog.objects.create(
        import_type=ImportLog.ImportType.YOUNG_MEMBERS, imported_by=admin_user,
        file_name='young.xlsx', file_path=SimpleUploadedFile('young.xlsx', data.getvalue()),
    )
    service = ExcelImportService(log)
    service.process_import()
    return service, YoungMember.objects.get(first_name='Noa')


def test_young_health_data_requires_consent(admin_user):
    service, young = _run_young_import(admin_user)
    assert young.allergies == '' and young.health_consent_at is None
    assert any('non importées' in w for w in service.warnings)


def test_young_health_data_kept_with_consent(admin_user):
    _, young = _run_young_import(admin_user, accord_sante='oui', accord_sante_par='Marc Sante (père)')
    assert young.allergies == 'Lactose'
    assert young.health_consent_by == 'Marc Sante (père)'


@pytest.mark.parametrize('import_type', ['children', 'young_members'])
def test_template_documents_consent_columns(import_type):
    columns = list(generate_template_excel(import_type).columns)
    position = columns.index('notes_medicales')
    assert columns[position + 1:position + 3] == ['accord_sante', 'accord_sante_par']

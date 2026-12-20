"""
Tests pour l'app imports — modèle ImportLog.
"""
import io

import pytest
from django.core.files.storage import FileSystemStorage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from openpyxl import Workbook

from apps.accounts.models import User
from apps.imports.models import ImportLog


@pytest.mark.django_db
class TestImportLog:

    def test_create_import_log(self):
        from apps.accounts.models import User
        user = User.objects.create_user(
            username='importuser', email='import@example.com', password='Pass123!'
        )
        log = ImportLog.objects.create(
            imported_by=user,
            file_name='members_2026.xlsx',
        )
        assert log.pk is not None
        assert str(log)

    def test_import_file_uses_filesystem_storage(self):
        storage = ImportLog._meta.get_field('file_path').storage
        assert isinstance(storage, FileSystemStorage)


@pytest.mark.django_db
class TestImportCreateView:

    def test_create_import_accepts_xlsx_without_server_error(self, client, monkeypatch):
        user = User.objects.create_user(
            username='admin_import',
            email='admin.import@example.com',
            password='Pass123!',
            role='admin',
        )
        client.force_login(user)

        def _noop_process_import(self):
            return None

        monkeypatch.setattr('apps.imports.views.ExcelImportService.process_import', _noop_process_import)

        workbook = Workbook()
        workbook.active.append(['nom', 'prenom'])
        workbook.active.append(['Doe', 'Jane'])
        workbook_data = io.BytesIO()
        workbook.save(workbook_data)
        uploaded = SimpleUploadedFile(
            'children.xlsx',
            workbook_data.getvalue(),
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        )

        response = client.post(
            reverse('imports:create'),
            data={
                'import_type': ImportLog.ImportType.CHILDREN,
                'file_path': uploaded,
            },
        )

        assert response.status_code == 302
        assert ImportLog.objects.count() == 1


@pytest.mark.django_db
class TestChildClassImport:
    def _service_and_row(self, **overrides):
        import pandas as pd
        from apps.imports.services import ExcelImportService
        data = {
            'prenom': 'Test', 'nom': 'Enfant', 'date_naissance': '01/01/2016',
            'genre': 'F', 'nom_pere': 'Parent Test', 'telephone_pere': '0694123456',
            'classe_nom': 'Classe source', 'classe_age_min': 3, 'classe_age_max': 5,
            'classe_salle': 'Salle source', 'classe_capacite': 30,
        }
        data.update(overrides)
        service = ExcelImportService(None)
        mapping = {
            'prenom': 'first_name', 'nom': 'last_name', 'date_naissance': 'date_of_birth',
            'genre': 'gender', 'nom_pere': 'father_name', 'telephone_pere': 'father_phone',
        }
        return service, pd.Series(data), mapping

    def test_explicit_class_created_and_reused_on_second_import(self):
        from django.db import transaction
        from apps.bibleclub.models import AgeGroup, BibleClass, Child
        service, row, mapping = self._service_and_row()
        for _ in range(2):
            with transaction.atomic():
                service._process_child_row(row, mapping, 1)
        child = Child.objects.get(first_name='Test', last_name='Enfant')
        assert child.bible_class.age_group.name == 'Classe source'
        assert (child.bible_class.age_group.min_age, child.bible_class.age_group.max_age) == (3, 5)
        assert child.bible_class.room == 'Salle source'
        assert child.bible_class.max_capacity == 30
        assert AgeGroup.objects.filter(name='Classe source').count() == 1
        assert BibleClass.objects.filter(age_group__name='Classe source').count() == 1
        assert service.created_count == 1 and service.updated_count == 1
        assert any('classe explicite conservée' in warning for warning in service.warnings)

    def test_partial_class_rejected_without_writes(self):
        from django.core.exceptions import ValidationError
        from django.db import transaction
        from apps.bibleclub.models import AgeGroup, Child
        service, row, mapping = self._service_and_row(classe_salle='')
        with pytest.raises(ValidationError), transaction.atomic():
            service._process_child_row(row, mapping, 1)
        assert not AgeGroup.objects.filter(name='Classe source').exists()
        assert not Child.objects.filter(first_name='Test', last_name='Enfant').exists()

    def test_conflicting_existing_age_group_rejected(self):
        from django.core.exceptions import ValidationError
        from django.db import transaction
        from apps.bibleclub.models import AgeGroup, BibleClass
        AgeGroup.objects.create(name='Classe source', min_age=6, max_age=7)
        service, row, mapping = self._service_and_row()
        with pytest.raises(ValidationError), transaction.atomic():
            service._process_child_row(row, mapping, 1)
        assert not BibleClass.objects.filter(age_group__name='Classe source').exists()

    def test_legacy_file_uses_age_assignment(self):
        from datetime import date
        from django.db import transaction
        from apps.bibleclub.models import AgeGroup, BibleClass, Child
        group = AgeGroup.objects.create(name='Tranche legacy', min_age=0, max_age=15)
        existing = BibleClass.objects.create(age_group=group, room='Legacy', max_capacity=30)
        service, row, mapping = self._service_and_row(date_naissance=f'01/01/{date.today().year - 8}')
        row = row.drop([column for column in row.index if column.startswith('classe_')])
        with transaction.atomic():
            service._process_child_row(row, mapping, 1)
        assert Child.objects.get(first_name='Test', last_name='Enfant').bible_class == existing

    def test_template_and_instructions_have_same_columns(self):
        from apps.imports.services import generate_template_excel
        from apps.imports.views import _get_column_descriptions, _get_required_columns, _get_column_formats
        columns = generate_template_excel('children').columns
        assert len(columns) == 25
        assert list(columns[-5:]) == [
            'classe_nom', 'classe_age_min', 'classe_age_max', 'classe_salle', 'classe_capacite'
        ]
        for getter in (_get_column_descriptions, _get_required_columns, _get_column_formats):
            assert len(getter('children')) == len(columns)

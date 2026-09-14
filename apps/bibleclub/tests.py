"""
Tests pour l'app bibleclub — modèles, validations.
"""
import re
import pytest
from datetime import date, datetime, timedelta
from io import BytesIO
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.http import HttpResponse
from PIL import Image
from django.template.loader import render_to_string
from django.urls import reverse

from apps.bibleclub.models import AgeGroup, BibleClass, Child, Session, Attendance, Monitor
from apps.core.pdf_service import PDFService
from test_factories import UserFactory


# =============================================================================
# MODELS
# =============================================================================

@pytest.mark.django_db
class TestAgeGroup:

    def test_create_age_group(self):
        ag = AgeGroup.objects.create(name='Petits', min_age=3, max_age=6)
        assert ag.pk is not None
        assert 'Petits' in str(ag)

    def test_clean_min_greater_than_max(self):
        ag = AgeGroup(name='Invalid', min_age=10, max_age=5)
        with pytest.raises(ValidationError):
            ag.clean()


@pytest.mark.django_db
class TestBibleClass:

    def test_create_class(self):
        ag = AgeGroup.objects.create(name='Moyens', min_age=7, max_age=10)
        bc = BibleClass.objects.create(age_group=ag, room='Salle A', max_capacity=20)
        assert bc.pk is not None
        assert str(bc)

    def test_children_count_empty(self):
        ag = AgeGroup.objects.create(name='Grands', min_age=11, max_age=14)
        bc = BibleClass.objects.create(age_group=ag, room='Salle B')
        assert bc.children_count == 0


@pytest.mark.django_db
class TestBibleClassViews:

    def test_create_class_from_view(self, authenticated_client):
        ag = AgeGroup.objects.create(name='Primaires', min_age=6, max_age=8)

        response = authenticated_client.post(reverse('bibleclub:bible_class_create'), {
            'age_group': ag.pk,
            'room': 'Salle B',
            'max_capacity': '20',
        })

        bible_class = BibleClass.objects.get(age_group=ag, room='Salle B')
        assert response.status_code == 302
        assert bible_class.max_capacity == 20

    def test_add_multiple_monitors_to_class(self, authenticated_client):
        User = get_user_model()
        ag = AgeGroup.objects.create(name='Ados', min_age=12, max_age=15)
        bible_class = BibleClass.objects.create(age_group=ag, room='Salle C')
        user_one = User.objects.create_user(username='monitor_one', password='password123')
        user_two = User.objects.create_user(username='monitor_two', password='password123')

        response = authenticated_client.post(reverse('bibleclub:class_add_monitors', args=[bible_class.pk]), {
            'users': [user_one.pk, user_two.pk],
            'role': 'moniteur',
        })

        assert response.status_code == 302
        assert Monitor.objects.filter(bible_class=bible_class).count() == 2


@pytest.mark.django_db
class TestClassChildrenPrint:

    @pytest.fixture
    def bible_class(self, age_group):
        return BibleClass.objects.create(age_group=age_group, room='Arche', max_capacity=12)

    @pytest.fixture
    def rendered_pdfs(self, monkeypatch):
        """Remplace WeasyPrint : garde le HTML rendu pour l'inspecter."""
        rendered = []

        def fake_generate_pdf(template_name, context, filename=None, request=None):
            context['print_date'] = datetime(2026, 9, 11, 10, 0)
            rendered.append({
                'html': render_to_string(template_name, context, request=request),
                'filename': filename,
            })
            return HttpResponse(b'%PDF-test', content_type='application/pdf')

        monkeypatch.setattr(PDFService, 'generate_pdf', staticmethod(fake_generate_pdf))
        return rendered

    def _child(self, bible_class, **fields):
        data = {
            'first_name': 'Lea',
            'last_name': 'Martin',
            'date_of_birth': date(2018, 3, 14),
            'gender': 'F',
            'bible_class': bible_class,
        }
        data.update(fields)
        return Child.objects.create(**data)

    def _monitor(self, bible_class, **user_fields):
        return Monitor.objects.create(user=UserFactory(role='moniteur', **user_fields), bible_class=bible_class)

    def test_lists_active_children_of_the_class_with_useful_details(
        self, authenticated_client, bible_class, age_group, rendered_pdfs
    ):
        self._child(
            bible_class,
            father_name='Pierre Martin',
            father_phone='0694111222',
            mother_name='Julie Martin',
            mother_phone='0694333444',
            emergency_contact='Tante Rose',
            emergency_phone='0694555666',
            allergies='Arachides',
            needs_transport=True,
        )
        self._child(bible_class, first_name='Hugo', last_name='Absent', is_active=False)
        other_class = BibleClass.objects.create(age_group=age_group, room='Autre salle')
        self._child(other_class, first_name='Noe', last_name='Ailleurs')
        monitor = self._monitor(bible_class, first_name='Sarah', last_name='Monitrice')
        monitor.is_lead = True
        monitor.phone = '0694777888'
        monitor.save()

        response = authenticated_client.get(reverse('bibleclub:class_print_children', args=[bible_class.pk]))

        assert response.status_code == 200
        assert response['Content-Type'] == 'application/pdf'
        html = rendered_pdfs[0]['html']
        for expected in (
            'Martin', 'Lea', '14/03/2018', 'Pierre Martin', '0694111222', 'Julie Martin',
            '0694333444', 'Tante Rose', '0694555666', 'Arachides', 'Sarah Monitrice', '0694777888',
        ):
            assert expected in html
        assert 'Absent' not in html
        assert 'Ailleurs' not in html
        assert rendered_pdfs[0]['filename'] == 'liste_classe_6-8-ans-arche.pdf'

    def test_monitor_can_print_own_class(self, client, bible_class, rendered_pdfs):
        monitor = self._monitor(bible_class)
        client.force_login(monitor.user)

        response = client.get(reverse('bibleclub:class_print_children', args=[bible_class.pk]))

        assert response.status_code == 200
        assert len(rendered_pdfs) == 1

    def test_monitor_cannot_print_another_class(self, client, bible_class, age_group, rendered_pdfs):
        other_class = BibleClass.objects.create(age_group=age_group, room='Autre salle')
        monitor = self._monitor(other_class)
        client.force_login(monitor.user)

        response = client.get(reverse('bibleclub:class_print_children', args=[bible_class.pk]))

        assert response.status_code == 302
        assert response['Location'] == reverse('bibleclub:home')
        assert rendered_pdfs == []

    def test_class_pages_offer_the_print_button(self, authenticated_client, bible_class):
        print_url = reverse('bibleclub:class_print_children', args=[bible_class.pk])

        detail = authenticated_client.get(reverse('bibleclub:class_detail', args=[bible_class.pk]))
        listing = authenticated_client.get(reverse('bibleclub:class_list'))

        assert print_url in detail.content.decode()
        assert print_url in listing.content.decode()

    def test_real_pdf_is_generated_in_landscape(self, authenticated_client, bible_class):
        from apps.core.pdf_service import _get_weasyprint
        try:
            HTML, CSS, _ = _get_weasyprint()
        except ImportError:
            pytest.skip('WeasyPrint indisponible sur cette machine')
        self._child(bible_class)

        response = authenticated_client.get(reverse('bibleclub:class_print_children', args=[bible_class.pk]))

        assert response.status_code == 200
        assert response.content.startswith(b'%PDF')
        # Le gabarit impose le paysage : il doit l'emporter sur le A4 portrait du CSS commun.
        html = render_to_string('bibleclub/pdf/class_children_list.html', {
            'bible_class': bible_class,
            'children': list(bible_class.children.all()),
            'monitors': [],
        })
        page = HTML(string=html).render(stylesheets=[CSS(string=PDFService.BASE_CSS)]).pages[0]
        assert page.width > page.height


@pytest.mark.django_db
class TestChild:

    def test_create_child(self):
        ag = AgeGroup.objects.create(name='Petits', min_age=3, max_age=6)
        bc = BibleClass.objects.create(age_group=ag, room='Salle C')
        child = Child.objects.create(
            first_name='Léa',
            last_name='Martin',
            date_of_birth=date.today() - timedelta(days=365 * 5),
            bible_class=bc,
            father_name='Pierre Martin',
            father_phone='0694111222',
        )
        assert child.pk is not None
        assert child.full_name == 'Léa Martin'
        assert child.age >= 4

    def test_child_str(self):
        ag = AgeGroup.objects.create(name='Test', min_age=3, max_age=6)
        bc = BibleClass.objects.create(age_group=ag, room='R1')
        child = Child.objects.create(
            first_name='Lucas',
            last_name='Dupont',
            date_of_birth=date.today() - timedelta(days=365 * 4),
            bible_class=bc,
        )
        assert 'Lucas' in str(child)


@pytest.mark.django_db
class TestSession:

    def test_create_session(self):
        session = Session.objects.create(
            date=date.today(),
            theme='La création',
        )
        assert session.pk is not None
        assert str(session)

    def test_session_date_unique(self):
        Session.objects.create(date=date.today(), theme='Theme 1')
        with pytest.raises(Exception):
            Session.objects.create(date=date.today(), theme='Theme 2')


@pytest.mark.django_db
class TestAttendance:

    def test_record_attendance(self):
        ag = AgeGroup.objects.create(name='Att', min_age=3, max_age=6)
        bc = BibleClass.objects.create(age_group=ag, room='R2')
        child = Child.objects.create(
            first_name='Emma', last_name='Test',
            date_of_birth=date.today() - timedelta(days=365 * 5),
            bible_class=bc,
        )
        session = Session.objects.create(date=date.today(), theme='Test')
        att = Attendance.objects.create(
            session=session,
            child=child,
            bible_class=bc,
            status='present',
        )
        assert att.pk is not None


def _photo_upload(name='page.jpg'):
    buffer = BytesIO()
    Image.new('RGB', (1200, 1600), 'white').save(buffer, 'JPEG')
    return SimpleUploadedFile(name, buffer.getvalue(), content_type='image/jpeg')


def _pdf_bytes():
    buffer = BytesIO()
    pages = [Image.new('RGB', (600, 800), 'white') for _ in range(2)]
    pages[0].save(buffer, 'PDF', save_all=True, append_images=pages[1:])
    return buffer.getvalue()


def _pdf_page_count(data):
    return len(re.findall(rb'/Type\s*/Page(?!s)', data))


@pytest.mark.django_db
class TestChildEngagementForm:

    @pytest.fixture
    def bible_class(self, age_group):
        return BibleClass.objects.create(age_group=age_group, room='Arche')

    @pytest.fixture
    def child(self, bible_class):
        return Child.objects.create(
            first_name='Lea',
            last_name='Martin',
            date_of_birth=date(2018, 3, 14),
            gender='F',
            bible_class=bible_class,
            father_name='Pierre Martin',
            father_phone='0694111222',
        )

    def _post_edit(self, client, child, **extra):
        data = {
            'first_name': child.first_name,
            'last_name': child.last_name,
            'date_of_birth': '2018-03-14',
            'gender': 'F',
            'bible_class': child.bible_class_id,
            'father_name': child.father_name,
            'father_phone': child.father_phone,
        }
        data.update(extra)
        return client.post(reverse('bibleclub:child_edit', args=[child.pk]), data)

    def _stored_bytes(self, child):
        child.refresh_from_db()
        with child.engagement_form.open('rb') as stored:
            return stored.read()

    def _monitor_client(self, client, bible_class):
        monitor = Monitor.objects.create(user=UserFactory(role='moniteur'), bible_class=bible_class)
        client.force_login(monitor.user)
        return client

    def test_two_photos_are_stored_as_one_two_page_pdf(self, authenticated_client, child):
        response = self._post_edit(
            authenticated_client, child,
            engagement_page_1=_photo_upload('page1.jpg'),
            engagement_page_2=_photo_upload('page2.jpg'),
        )

        assert response.status_code == 302
        data = self._stored_bytes(child)
        assert data.startswith(b'%PDF-')
        assert _pdf_page_count(data) == 2
        assert child.engagement_form_uploaded_at is not None
        # Le chemin de stockage ne doit pas révéler l'identité de l'enfant.
        assert child.engagement_form.name.startswith('bibleclub/engagements/')
        assert 'martin' not in child.engagement_form.name.lower()

    def test_pdf_is_kept_as_sent(self, authenticated_client, child):
        pdf = _pdf_bytes()

        response = self._post_edit(
            authenticated_client, child,
            engagement_page_1=SimpleUploadedFile('fiche.pdf', pdf, content_type='application/pdf'),
        )

        assert response.status_code == 302
        assert self._stored_bytes(child) == pdf

    def test_pdf_with_another_page_is_rejected(self, authenticated_client, child):
        response = self._post_edit(
            authenticated_client, child,
            engagement_page_1=SimpleUploadedFile('fiche.pdf', _pdf_bytes(), content_type='application/pdf'),
            engagement_page_2=_photo_upload(),
        )

        assert response.status_code == 200
        assert "Un PDF doit contenir toute la fiche" in response.content.decode()
        child.refresh_from_db()
        assert not child.engagement_form

    def test_unreadable_file_is_rejected(self, authenticated_client, child):
        response = self._post_edit(
            authenticated_client, child,
            engagement_page_1=SimpleUploadedFile('page.jpg', b'pas une image', content_type='image/jpeg'),
        )

        assert response.status_code == 200
        assert "Page 1 : fichier non reconnu" in response.content.decode()
        child.refresh_from_db()
        assert not child.engagement_form

    def test_replacing_the_form_deletes_the_previous_file(
        self, authenticated_client, child, django_capture_on_commit_callbacks
    ):
        self._post_edit(authenticated_client, child, engagement_page_1=_photo_upload())
        child.refresh_from_db()
        previous_name = child.engagement_form.name
        storage = child.engagement_form.storage

        with django_capture_on_commit_callbacks(execute=True):
            self._post_edit(authenticated_client, child, engagement_page_1=_photo_upload())

        child.refresh_from_db()
        assert child.engagement_form.name != previous_name
        assert storage.exists(child.engagement_form.name)
        assert not storage.exists(previous_name)

    def test_removing_the_form(self, authenticated_client, child, django_capture_on_commit_callbacks):
        self._post_edit(authenticated_client, child, engagement_page_1=_photo_upload())
        child.refresh_from_db()
        previous_name = child.engagement_form.name
        storage = child.engagement_form.storage

        with django_capture_on_commit_callbacks(execute=True):
            self._post_edit(authenticated_client, child, engagement_remove='on')

        child.refresh_from_db()
        assert not child.engagement_form
        assert child.engagement_form_uploaded_at is None
        assert not storage.exists(previous_name)

    def test_editing_other_fields_keeps_the_form(self, authenticated_client, child):
        self._post_edit(authenticated_client, child, engagement_page_1=_photo_upload())
        child.refresh_from_db()
        name = child.engagement_form.name

        self._post_edit(authenticated_client, child, notes='Aime chanter')

        child.refresh_from_db()
        assert child.engagement_form.name == name
        assert child.notes == 'Aime chanter'

    def test_monitor_of_the_class_can_view_the_form(self, authenticated_client, client, child, bible_class):
        self._post_edit(authenticated_client, child, engagement_page_1=_photo_upload())
        authenticated_client.logout()
        monitor_client = self._monitor_client(client, bible_class)

        response = monitor_client.get(reverse('bibleclub:child_engagement_form', args=[child.pk]))

        assert response.status_code == 200
        assert response['Content-Type'] == 'application/pdf'
        assert 'fiche_engagement_martin_lea.pdf' in response['Content-Disposition']
        assert 'no-store' in response['Cache-Control']
        assert b''.join(response.streaming_content).startswith(b'%PDF-')

    def test_monitor_of_another_class_cannot_view_the_form(
        self, authenticated_client, client, child, age_group
    ):
        self._post_edit(authenticated_client, child, engagement_page_1=_photo_upload())
        authenticated_client.logout()
        other_class = BibleClass.objects.create(age_group=age_group, room='Autre salle')
        monitor_client = self._monitor_client(client, other_class)

        response = monitor_client.get(reverse('bibleclub:child_engagement_form', args=[child.pk]))

        assert response.status_code == 302
        assert response['Location'] == reverse('bibleclub:children_list')

    def test_missing_form_returns_404(self, authenticated_client, child):
        response = authenticated_client.get(reverse('bibleclub:child_engagement_form', args=[child.pk]))

        assert response.status_code == 404

    def test_pages_offer_the_engagement_form(self, authenticated_client, child):
        form_page = authenticated_client.get(reverse('bibleclub:child_edit', args=[child.pk])).content.decode()
        assert 'capture="environment"' in form_page
        assert 'name="engagement_page_1"' in form_page
        assert 'name="engagement_page_2"' in form_page

        self._post_edit(authenticated_client, child, engagement_page_1=_photo_upload())
        detail = authenticated_client.get(reverse('bibleclub:child_detail', args=[child.pk])).content.decode()
        assert reverse('bibleclub:child_engagement_form', args=[child.pk]) in detail

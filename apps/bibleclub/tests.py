"""
Tests pour l'app bibleclub — modèles, validations.
"""
import pytest
from datetime import date, datetime, timedelta
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.http import HttpResponse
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

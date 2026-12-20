"""Données de santé des mineurs : accord obligatoire et purge à la fin de l'inscription."""
from datetime import date, timedelta

import pytest
from django.core.management import call_command
from django.utils import timezone

from apps.bibleclub.forms import ChildForm
from apps.bibleclub.models import Child
from apps.young.forms import YoungMemberForm
from apps.young.models import YoungMember


def _child_data(**overrides):
    data = {
        'first_name': 'Léa',
        'last_name': 'Martin',
        'date_of_birth': (date.today() - timedelta(days=365 * 8)).isoformat(),
        'gender': Child._meta.get_field('gender').choices[0][0],
        'mother_name': 'Anne Martin',
        'mother_phone': '0694000000',
    }
    data.update(overrides)
    return data


@pytest.mark.django_db
def test_child_without_health_data_needs_no_consent():
    form = ChildForm(data=_child_data())
    assert form.is_valid(), form.errors


@pytest.mark.django_db
def test_child_health_data_requires_consent():
    form = ChildForm(data=_child_data(allergies='Arachide'))
    assert not form.is_valid()
    assert 'health_consent' in form.errors


@pytest.mark.django_db
def test_child_consent_requires_who_gave_it():
    form = ChildForm(data=_child_data(allergies='Arachide', health_consent='on'))
    assert not form.is_valid()
    assert 'health_consent_by' in form.errors


@pytest.mark.django_db
def test_child_consent_is_recorded():
    form = ChildForm(data=_child_data(allergies='Arachide', health_consent='on', health_consent_by='Anne Martin'))
    assert form.is_valid(), form.errors
    child = form.save()

    assert child.health_consent_at is not None
    assert child.health_consent_by == 'Anne Martin'

    # En édition, l'accord déjà donné suffit.
    edit = ChildForm(data=_child_data(allergies='Arachide, kiwi'), instance=child)
    assert edit.is_valid(), edit.errors


@pytest.mark.django_db
def test_clearing_health_data_clears_consent():
    form = ChildForm(data=_child_data(allergies='Arachide', health_consent='on', health_consent_by='Anne Martin'))
    child = form.save() if form.is_valid() else None
    assert child is not None

    edit = ChildForm(data=_child_data(), instance=child)
    assert edit.is_valid(), edit.errors
    child = edit.save()
    assert child.health_consent_at is None


@pytest.mark.django_db
def test_youth_health_data_requires_consent():
    form = YoungMemberForm(data={
        'first_name': 'Noah', 'last_name': 'Pierre',
        'date_of_birth': (date.today() - timedelta(days=365 * 15)).isoformat(),
        'gender': YoungMember._meta.get_field('gender').choices[0][0],
        'status': YoungMember._meta.get_field('status').default,
        'medical_notes': 'Asthme',
    })
    form.is_valid()
    assert 'health_consent' in form.errors


def _make_child(active, months_ago, allergies='Arachide'):
    child = Child.objects.create(
        first_name='Tom', last_name='Durand',
        date_of_birth=date.today() - timedelta(days=365 * 7),
        gender=Child._meta.get_field('gender').choices[0][0],
        mother_name='M', mother_phone='0694000000',
        allergies=allergies, health_consent_at=timezone.now(), health_consent_by='M',
        is_active=active,
    )
    Child.objects.filter(pk=child.pk).update(updated_at=timezone.now() - timedelta(days=30 * months_ago))
    return child


@pytest.mark.django_db
def test_purge_clears_only_inactive_and_old_records():
    old_inactive = _make_child(active=False, months_ago=13)
    recent_inactive = _make_child(active=False, months_ago=2)
    old_active = _make_child(active=True, months_ago=13)

    call_command('purge_health_data', verbosity=0)

    for child in (old_inactive, recent_inactive, old_active):
        child.refresh_from_db()
    assert old_inactive.allergies == '' and old_inactive.health_consent_at is None
    assert recent_inactive.allergies == 'Arachide'
    assert old_active.allergies == 'Arachide'


@pytest.mark.django_db
def test_purge_dry_run_changes_nothing():
    child = _make_child(active=False, months_ago=13)
    call_command('purge_health_data', '--dry-run', verbosity=0)
    child.refresh_from_db()
    assert child.allergies == 'Arachide'

"""Régressions des bloquants trouvés au parcours utilisateur de décembre 2026.

Voir docs/PARCOURS_UTILISATEUR_2026-12.md (P-01, P-02, P-09, P-10, P-18).
"""

import os
import subprocess
import sys
from datetime import date
from decimal import Decimal

import pytest
from django.conf import settings
from django.http import HttpResponse
from django.template.loader import render_to_string
from django.urls import reverse

from apps.accounts.views import _merge_edited_roles
from apps.communication.models import Announcement
from apps.finance.models import Budget, BudgetCategory, BudgetItem
from apps.groups.models import Group
from apps.inventory.models import Category, Equipment
from apps.transport.models import DriverProfile
from test_factories import FinancialTransactionFactory, MemberFactory, UserFactory


@pytest.fixture
def admin_client(client, db):
    client.force_login(UserFactory(role="admin", is_staff=True))
    return client


@pytest.fixture
def pdf_as_html(monkeypatch):
    """Rend le gabarit des exports PDF sans WeasyPrint : vérifie le contexte."""

    def fake_generate_pdf(template_name, context, filename, request=None, **kwargs):
        return HttpResponse(render_to_string(template_name, context, request=request))

    monkeypatch.setattr(
        "apps.core.export_views.PDFService.generate_pdf",
        staticmethod(fake_generate_pdf),
    )


# --- P-02 : les actions des finances partent en POST --------------------------


@pytest.mark.django_db
def test_validate_button_posts_and_validates(client):
    user = UserFactory(role="finance")
    client.force_login(user)
    transaction = FinancialTransactionFactory(
        transaction_type="don", status="en_attente", amount=Decimal("10")
    )
    url = reverse("finance:transaction_validate", args=[transaction.pk])

    page = client.get(
        reverse("finance:transaction_detail", args=[transaction.pk])
    ).content.decode()
    assert f'<form method="post" action="{url}"' in page
    assert f'<a href="{url}"' not in page

    response = client.post(url)
    assert response.status_code == 302
    transaction.refresh_from_db()
    assert transaction.status == "valide"


@pytest.mark.django_db
def test_budget_submit_button_posts(admin_client):
    budget = Budget.objects.create(
        name="Budget test", year=date.today().year, total_requested=Decimal("100")
    )
    category = BudgetCategory.objects.create(name="Matériel")
    BudgetItem.objects.create(
        budget=budget,
        category=category,
        description="Micros",
        requested_amount=Decimal("100"),
    )
    url = reverse("finance:budget_submit", kwargs={"budget_id": budget.id})

    page = admin_client.get(
        reverse("finance:budget_detail", kwargs={"budget_id": budget.id})
    ).content.decode()
    assert f'<form method="post" action="{url}"' in page

    admin_client.post(url)
    budget.refresh_from_db()
    assert budget.status == Budget.Status.SUBMITTED


# --- P-09 : pages qui plantaient ------------------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize("name", ["exports:drivers_excel", "exports:drivers_print"])
def test_driver_exports(admin_client, pdf_as_html, name):
    driver = UserFactory(first_name="Jonas", last_name="Chauffeur", phone="0694000000")
    DriverProfile.objects.create(
        user=driver, vehicle_type="Minibus", capacity=8, is_available=True
    )

    response = admin_client.get(reverse(name) + "?active_only=1")

    assert response.status_code == 200


@pytest.mark.django_db
@pytest.mark.parametrize("name", ["exports:inventory_excel", "exports:inventory_print"])
def test_inventory_exports(admin_client, pdf_as_html, name):
    category = Category.objects.create(name="Audio")
    Equipment.objects.create(
        name="Console", category=category, quantity=1, location="Régie"
    )

    response = admin_client.get(reverse(name))

    assert response.status_code == 200


@pytest.mark.django_db
def test_inventory_categories_count_active_equipment(admin_client):
    category = Category.objects.create(name="Audio")
    Equipment.objects.create(
        name="Micro", category=category, condition=Equipment.Condition.GOOD
    )
    Equipment.objects.create(name="Ancien micro", category=category, is_active=False)

    response = admin_client.get(reverse("inventory:category_list"))

    assert response.status_code == 200
    listed = {c.pk: c for c in response.context["categories"]}
    assert listed[category.pk].equipment_count == 1
    assert listed[category.pk].active_equipment_count == 1


@pytest.mark.django_db
def test_delete_announcement_without_author(admin_client):
    announcement = Announcement.objects.create(
        title="Sans auteur", content="Texte", created_by=None
    )

    response = admin_client.get(
        reverse("communication:announcement_delete", args=[announcement.pk])
    )

    assert response.status_code == 200


@pytest.mark.django_db
def test_budget_category_delete_page_shows_usage(admin_client):
    category = BudgetCategory.objects.create(name="Formation")
    budget = Budget.objects.create(
        name="Budget", year=date.today().year, total_requested=Decimal("50")
    )
    BudgetItem.objects.create(
        budget=budget,
        category=category,
        description="Stage",
        requested_amount=Decimal("50"),
    )

    response = admin_client.get(
        reverse("finance:budget_category_delete", args=[category.pk])
    )

    assert response.status_code == 200
    assert response.context["budget_items_count"] == 1


# --- P-10 : tableau de bord des groupes pour leur responsable -----------------


@pytest.mark.django_db
def test_groups_dashboard_for_group_leader(client):
    leader_user = UserFactory(role="responsable_groupe")
    leader_member = MemberFactory(user=leader_user)
    mine = Group.objects.create(name="Mon groupe", leader=leader_member)
    Group.objects.create(name="Autre groupe", leader=MemberFactory())
    client.force_login(leader_user)

    response = client.get(reverse("groups:dashboard"))

    assert response.status_code == 200
    assert [s["group"] for s in response.context["groups_stats"]] == [mine]


# --- P-18 : modifier un compte ne retire plus de rôle --------------------------


@pytest.mark.django_db
def test_user_edit_form_offers_and_checks_all_roles(admin_client):
    target = UserFactory(role="moniteur,chauffeur")

    page = admin_client.get(
        reverse("accounts:user_update", args=[target.pk])
    ).content.decode()

    for role in ("chauffeur", "moniteur", "responsable_club", "membre", "finance"):
        assert f'value="{role}"' in page
    assert (
        page.count("checked") >= 2
    )  # moniteur et chauffeur pré-cochés (+ compte actif)


@pytest.mark.django_db
def test_user_edit_keeps_roles_on_phone_change(admin_client):
    target = UserFactory(role="moniteur,chauffeur", email="moniteur@example.com")

    admin_client.post(
        reverse("accounts:user_update", args=[target.pk]),
        {
            "first_name": target.first_name,
            "last_name": target.last_name,
            "email": target.email,
            "phone": "0694 11 22 33",
            "roles": ["moniteur", "chauffeur"],
            "is_active": "on",
        },
    )

    target.refresh_from_db()
    assert set(target.get_roles_list()) == {"moniteur", "chauffeur"}
    assert target.phone == "0694 11 22 33"


@pytest.mark.django_db
def test_merge_keeps_roles_the_author_cannot_assign():
    secretary = UserFactory(role="secretariat")
    target = UserFactory(role="chauffeur")

    assert _merge_edited_roles(secretary, target, []) == "chauffeur"
    assert _merge_edited_roles(secretary, target, ["membre", "finance"]) == "chauffeur"


@pytest.mark.django_db
def test_merge_falls_back_to_member():
    admin = UserFactory(role="admin")
    target = UserFactory(role="diacre")

    assert _merge_edited_roles(admin, target, []) == "membre"
    assert _merge_edited_roles(admin, target, ["membre", "diacre"]) == "diacre"


# --- P-01 : un poste de développement n'envoie rien pour de vrai -------------


def _dev_settings(extra_env):
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("DEV_ALLOW_", "DJANGO_SETTINGS"))
    }
    env.update(extra_env)
    code = (
        "import gestion_eebc.settings.dev as s;"
        'print(s.EMAIL_BACKEND);print(s.STRIPE_SECRET_KEY or "-");print(s.META_WHATSAPP_ACCESS_TOKEN or "-")'
    )
    out = subprocess.run(
        [sys.executable, "-W", "ignore", "-c", code],
        cwd=settings.BASE_DIR,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    return out.stdout.split()


def test_dev_settings_ignore_production_services():
    email, stripe, whatsapp = _dev_settings(
        {
            "EMAIL_BACKEND": "hostinger",
            "STRIPE_SECRET_KEY": "sk_live_exemple",
            "META_WHATSAPP_ACCESS_TOKEN": "jeton-exemple",
        }
    )

    assert email == "django.core.mail.backends.console.EmailBackend"
    assert stripe == "-"
    assert whatsapp == "-"


def test_dev_settings_keep_stripe_test_keys():
    _, stripe, _ = _dev_settings(
        {"STRIPE_SECRET_KEY": "sk_test_exemple", "STRIPE_PUBLIC_KEY": "pk_test_exemple"}
    )

    assert stripe == "sk_test_exemple"

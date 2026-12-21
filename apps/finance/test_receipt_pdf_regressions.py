"""Régressions du parcours de décembre 2026 : reçus PDF et destinataires d'événement.

Avant correction, aucun reçu PDF ne sortait :
- avec un membre lié, ``Member.get_full_name()`` n'existe pas (AttributeError) ;
- sans membre, le gabarit Jinja strict lisait ``operator_code`` absent du contexte.

WeasyPrint est remplacé par un faux module : on vérifie le HTML rendu, pas la mise
en page, et les tests ne dépendent pas des bibliothèques système (Pango, Cairo).
"""

import sys
import types
from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.urls import reverse

from apps.campaigns.models import Campaign, Donation
from apps.communication.services import NotificationService
from apps.events.models import EventRegistration
from test_factories import (
    EventFactory,
    FinancialTransactionFactory,
    MemberFactory,
    UserFactory,
)


@pytest.fixture
def fake_weasyprint(monkeypatch):
    """Capture le HTML transmis à WeasyPrint et renvoie un faux PDF."""
    rendered = []

    class FakeHTML:
        def __init__(self, string, base_url=None):
            rendered.append(string)

        def write_pdf(self, stylesheets=None):
            return b"%PDF-1.4 faux"

    class FakeCSS:
        def __init__(self, filename=None, string=None):
            pass

    module = types.ModuleType("weasyprint")
    module.HTML = FakeHTML
    module.CSS = FakeCSS
    monkeypatch.setitem(sys.modules, "weasyprint", module)
    return rendered


@pytest.fixture
def finance_client(client, db):
    user = UserFactory(role="finance", first_name="Tresor", last_name="Ier")
    client.force_login(user)
    return client


@pytest.mark.django_db
def test_transaction_receipt_with_member(finance_client, fake_weasyprint):
    member = MemberFactory(first_name="Lina", last_name="Donatrice")
    transaction = FinancialTransactionFactory(
        transaction_type="don", member=member, amount=Decimal("50.00")
    )

    response = finance_client.get(
        reverse("finance:transaction_receipt_pdf", args=[transaction.pk])
    )

    assert response.status_code == 200
    assert response["Content-Type"] == "application/pdf"
    assert "Lina Donatrice" in fake_weasyprint[0]
    assert "Code utilisateur" in fake_weasyprint[0]


@pytest.mark.django_db
def test_transaction_receipt_without_member(finance_client, fake_weasyprint):
    transaction = FinancialTransactionFactory(
        transaction_type="offrande", member=None, description="Offrande du culte"
    )

    response = finance_client.get(
        reverse("finance:transaction_receipt_pdf", args=[transaction.pk])
    )

    assert response.status_code == 200
    assert "Offrande du culte" in fake_weasyprint[0]


@pytest.mark.django_db
def test_campaign_donation_receipt(finance_client, fake_weasyprint):
    campaign = Campaign.objects.create(
        name="Sono",
        goal_amount=Decimal("1000"),
        start_date=date.today() - timedelta(days=10),
        end_date=date.today() + timedelta(days=10),
    )
    donation = Donation.objects.create(
        campaign=campaign, donor_name="Jean Donateur", amount=Decimal("20")
    )

    response = finance_client.get(
        reverse("campaigns:donation_receipt_pdf", args=[donation.pk])
    )

    assert response.status_code == 200
    assert "Jean Donateur" in fake_weasyprint[0]
    assert "Code utilisateur" in fake_weasyprint[0]


@pytest.mark.django_db
def test_event_recipients_use_registered_accounts():
    event = EventFactory()
    user = UserFactory(
        email="inscrit@example.com", first_name="Ana", last_name="Inscrite"
    )
    EventRegistration.objects.create(event=event, user=user)

    recipients = NotificationService._get_event_recipients(event)

    assert recipients == [{"email": "inscrit@example.com", "name": "Ana Inscrite"}]


@pytest.mark.django_db
def test_event_recipients_fall_back_to_active_members():
    event = EventFactory()
    MemberFactory(
        email="actif@example.com", first_name="Paul", last_name="Actif", status="actif"
    )
    MemberFactory(email="parti@example.com", status="transfere")

    recipients = NotificationService._get_event_recipients(event)

    assert {"email": "actif@example.com", "name": "Paul Actif"} in recipients
    assert all(r["email"] != "parti@example.com" for r in recipients)

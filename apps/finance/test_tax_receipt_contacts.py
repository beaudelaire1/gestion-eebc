"""Le reçu fiscal doit permettre de joindre l'organisme.

C'est le seul document que le donateur conserve et présente à l'administration.
Il ne portait que la dénomination et l'adresse postale : un donateur constatant
une erreur de montant ou d'adresse n'avait aucun moyen de réponse. Les reçus de
don, eux, affichaient déjà une ligne de contact.
"""

import importlib
from decimal import Decimal
from types import SimpleNamespace

from django.template.loader import render_to_string

from apps.core import church
from apps.finance import pdf_service


def _fake_receipt():
    return SimpleNamespace(total_amount=Decimal('120.00'))


def test_context_carries_contact_details():
    context = pdf_service.build_tax_receipt_context(_fake_receipt())

    assert context['church_email']
    assert 'church_phone' in context


def test_rendered_receipt_shows_how_to_reach_the_church():
    context = pdf_service.build_tax_receipt_context(_fake_receipt())
    context['church_phone'] = '+594 594 00 00 00'
    context['church_email'] = 'contact@example.test'

    html = render_to_string('finance/tax_receipt_pdf.html', context)

    assert 'contact@example.test' in html
    assert '+594 594 00 00 00' in html


def test_identity_survives_environment_variables_set_to_empty(monkeypatch):
    """Une variable définie mais vide ne doit pas effacer l'organisme."""
    for name in ('CHURCH_NAME', 'CHURCH_ADDRESS', 'CHURCH_EMAIL', 'CHURCH_CITY'):
        monkeypatch.setenv(name, '')

    reloaded = importlib.reload(church)
    try:
        assert reloaded.CHURCH_INFO['name']
        assert reloaded.CHURCH_INFO['address']
        assert reloaded.CHURCH_INFO['email']
        # La ville etait lue par os.environ.get, qui ne traite pas une chaine
        # vide comme absente : le recu de don annoncait « , le 7 decembre ».
        assert reloaded.CHURCH_INFO['city'] == 'Cayenne'
    finally:
        monkeypatch.undo()
        importlib.reload(church)
        importlib.reload(pdf_service)


def test_context_carries_the_issuing_city():
    """La ville d'emission vient de l'identite partagee, pas du template."""
    context = pdf_service.build_tax_receipt_context(_fake_receipt())

    assert context['church_city'] == church.CHURCH_INFO['city']


def test_rendered_receipt_takes_the_city_from_the_context():
    """La ville etait codee en dur dans le template du recu fiscal.

    Le reste de l'identite venait de CHURCH_INFO : un organisme emettant
    depuis une autre commune voyait son recu fiscal et ses recus de don
    annoncer deux villes differentes.
    """
    context = pdf_service.build_tax_receipt_context(_fake_receipt())
    context['church_city'] = 'Saint-Laurent-du-Maroni'

    html = render_to_string('finance/tax_receipt_pdf.html', context)

    assert 'Fait à Saint-Laurent-du-Maroni' in html
    assert 'Fait à Cayenne' not in html

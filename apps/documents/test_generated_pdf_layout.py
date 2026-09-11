"""Mise en page et charte des documents générés, pour chacun des huit types.

Défauts constatés sur les PDF réels avant la refonte :

- chaque type portait sa propre couleur (rose, vert, jaune...) au lieu de la
  charte de l'église, et tous empilaient les mêmes cartes encadrées ;
- les polices n'étaient que nommées (Aptos, Cambria, Segoe) : absentes de
  l'image de production, elles retombaient toutes sur DejaVu ;
- le courrier affichait deux fois son objet ;
- l'en-tête et le pied, dans les marges de page, ne prenaient que la moitié de
  la largeur, et des blocs sortaient de la marge droite.
"""

from datetime import date
from pathlib import Path

import pytest
from django.conf import settings
from django.template.loader import render_to_string

from apps.documents.generation import CHARTER, build_generated_document_context
from apps.documents.models import GeneratedDocument

pytestmark = pytest.mark.django_db

ALL_KINDS = [kind for kind, _ in GeneratedDocument.Kind.choices]
BODY = ''.join(
    f'<h2>Section {i}</h2><p>Paragraphe {i} du document, assez long pour remplir la page '
    'et vérifier la continuité de la mise en page sur une seconde feuille.</p>'
    for i in range(1, 25)
)
# Couleurs propres à chaque type avant la refonte.
LEGACY_ACCENTS = ('#2d6cdf', '#13857d', '#d94b71', '#1fa66d', '#5867e8', '#d29a1f', '#4f6b8a')


def _walk(box):
    yield box
    for child in getattr(box, 'children', ()) or ():
        yield from _walk(child)


def _with_class(box, class_name):
    return [
        b for b in _walk(box)
        if getattr(b, 'element', None) is not None
        and class_name in (b.element.get('class') or '').split()
    ]


def _text(box):
    return ' '.join(b.text for b in _walk(box) if getattr(b, 'text', None))


def _html(kind, body_html=BODY):
    logo = Path(settings.BASE_DIR) / 'static' / 'images' / 'eebc-logo.png'
    doc = GeneratedDocument(
        title='Assemblée générale ordinaire 2026',
        kind=kind,
        reference='EEBC/AG/2026/09',
        document_date=date(2026, 9, 11),
        recipient_name='Madame Marie Joseph',
        recipient_address='12 rue des Palmistes\n97300 Cayenne',
        subject='Réservation de la salle polyvalente pour le 18 octobre 2026',
        body_html=body_html,
        signature_name='Jean-Marc Alexandre',
        signature_title='Pasteur principal',
    )
    return render_to_string(
        'documents/generated/pdf_template.html',
        build_generated_document_context(doc, logo_path=logo.as_uri() if logo.exists() else ''),
    )


def _render_pages(kind, body_html=BODY):
    from weasyprint import HTML
    from weasyprint.formatting_structure import boxes

    pages = HTML(string=_html(kind, body_html), base_url=str(settings.BASE_DIR)).render().pages
    return pages, boxes.MarginBox


@pytest.mark.parametrize('kind', ALL_KINDS)
def test_nothing_overflows_the_right_margin(kind):
    pages, margin_box = _render_pages(kind)

    for number, page in enumerate(pages, start=1):
        root = next(c for c in page._page_box.children if not isinstance(c, margin_box))
        right_edge = root.content_box_x() + root.width
        overflowing = [
            (b.element.get('class') if getattr(b, 'element', None) is not None else type(b).__name__)
            for b in _walk(root)
            if hasattr(b, 'margin_width') and b.position_x + b.margin_width() > right_edge + 1
        ]
        assert not overflowing, f"page {number} : dépasse la marge droite : {overflowing[:5]}"


@pytest.mark.parametrize('kind', ALL_KINDS)
def test_letterhead_and_footer_span_the_text_width(kind):
    pages, margin_box = _render_pages(kind)
    root = next(c for c in pages[0]._page_box.children if not isinstance(c, margin_box))

    header = _with_class(pages[0]._page_box, 'doc-letterhead')[0]
    footer = _with_class(pages[0]._page_box, 'doc-footer')[0]
    assert header.padding_width() >= root.width - 1
    assert footer.padding_width() >= root.width - 1


@pytest.mark.parametrize('kind', ALL_KINDS)
def test_every_page_is_numbered_inside_the_footer(kind):
    pages, _ = _render_pages(kind)

    assert len(pages) > 1, 'le corps doit tenir sur plusieurs pages'
    for number, page in enumerate(pages, start=1):
        footer = _with_class(page._page_box, 'doc-footer')[0]
        assert f'Page {number} / {len(pages)}' in _text(footer)


def test_letter_states_its_subject_exactly_once():
    pages, _ = _render_pages('courrier', body_html='<p>Madame, Monsieur,</p>')

    text = ' '.join(_text(page._page_box) for page in pages)
    assert text.count('Objet') == 1
    assert text.count('Réservation de la salle polyvalente') == 1


@pytest.mark.parametrize('kind', ALL_KINDS)
def test_every_kind_follows_the_church_charter(kind):
    html = _html(kind).lower()

    for colour in CHARTER.values():
        assert colour.lower() in html
    for legacy in LEGACY_ACCENTS:
        assert legacy not in html, f"couleur hors charte {legacy} dans « {kind} »"


@pytest.mark.parametrize('kind', ALL_KINDS)
def test_charter_fonts_are_embedded_in_the_pdf(kind):
    """Sans polices embarquées, la production n'a que DejaVu."""
    from weasyprint import HTML

    pdf = HTML(string=_html(kind), base_url=str(settings.BASE_DIR)).write_pdf(uncompressed_pdf=True)

    # WeasyPrint nomme la police embarquée d'après la famille CSS.
    assert b'Poppins' in pdf
    assert b'Playfair' in pdf
    assert b'DejaVu' not in pdf

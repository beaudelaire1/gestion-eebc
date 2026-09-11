"""Rendu des documents générés : charte de l'église, composition par type, PDF WeasyPrint."""
from __future__ import annotations

from io import BytesIO
from pathlib import Path

from django.conf import settings
from django.template.loader import render_to_string
from django.utils import dateformat, timezone

from apps.core.church import CHURCH_INFO, church_contact_line

from .richtext import sanitize_generated_document_html


# Charte de l'église, telle que la portent le logo, les e-mails et les reçus :
# bleu marine pour l'écriture, bleu EEBC du logo pour l'identité, or pour les
# filets. Elle est commune à tous les types : chaque type se distinguait par sa
# propre couleur, si bien qu'aucun document ne ressemblait à l'église.
CHARTER = {
    'navy': '#10245D',
    'blue': '#0A36FF',
    'gold': '#C99818',
}

CHURCH_MOTTO = "La Bible, notre seule source d'autorité"

# Polices embarquées. L'image de production ne fournit que DejaVu : les polices
# seulement nommées (Aptos, Cambria, Segoe...) n'y existaient pas, et tous les
# PDF sortaient en DejaVu Sans, loin de ce que montrait un poste Windows.
FONT_FILES = {
    'poppins_regular': 'fonts/poppins/Poppins-Regular.ttf',
    'poppins_italic': 'fonts/poppins/Poppins-Italic.ttf',
    'poppins_medium': 'fonts/poppins/Poppins-Medium.ttf',
    'poppins_semibold': 'fonts/poppins/Poppins-SemiBold.ttf',
    'poppins_bold': 'fonts/poppins/Poppins-Bold.ttf',
    'playfair': 'fonts/playfair-display/PlayfairDisplay-Variable.ttf',
    'playfair_italic': 'fonts/playfair-display/PlayfairDisplay-Italic-Variable.ttf',
}

# La charte est commune ; la composition, elle, suit l'usage de chaque document.
KIND_LAYOUTS = {
    'courrier': {'layout': 'letter', 'kind_label': 'Courrier', 'recipient_label': 'Destinataire'},
    'convocation': {'layout': 'convocation', 'kind_label': 'Convocation', 'recipient_label': 'Personne convoquée'},
    'invitation': {'layout': 'invitation', 'kind_label': 'Invitation', 'recipient_label': "À l'attention de"},
    'attestation': {'layout': 'certificate', 'kind_label': 'Attestation', 'recipient_label': 'Bénéficiaire'},
    'note_service': {'layout': 'memo', 'kind_label': 'Note de service', 'recipient_label': 'Destinataires'},
    'compte_rendu': {'layout': 'minutes', 'kind_label': 'Compte rendu', 'recipient_label': 'Diffusion'},
    'rapport': {'layout': 'report', 'kind_label': 'Rapport', 'recipient_label': 'Diffusion'},
    'autre': {'layout': 'standard', 'kind_label': 'Document', 'recipient_label': 'Destinataire'},
}


def font_sources(*, for_screen=False) -> dict:
    """Adresse de chaque police : fichier local pour WeasyPrint, URL statique pour l'aperçu."""
    if for_screen:
        from django.templatetags.static import static

        return {key: static(path) for key, path in FONT_FILES.items()}
    static_root = Path(settings.BASE_DIR) / 'static'
    return {key: (static_root / path).as_uri() for key, path in FONT_FILES.items()}


def format_long_date(value) -> str:
    """Date d'acte en toutes lettres : « 1er septembre 2026 », « 11 septembre 2026 »."""
    if not hasattr(value, 'day'):
        return ''
    day = '1er' if value.day == 1 else str(value.day)
    return f"{day} {dateformat.format(value, 'F Y')}"


def get_generated_document_theme(doc) -> dict:
    """Charte commune, composition et libellés propres au type de document."""
    kind = KIND_LAYOUTS.get(getattr(doc, 'kind', ''), KIND_LAYOUTS['autre'])
    return {
        **CHARTER,
        **kind,
        'layout_template': f"documents/generated/layouts/{kind['layout']}.html",
        'kind_display': doc.get_kind_display(),
        'church_name': CHURCH_INFO['name'],
        'church_address': CHURCH_INFO['address'],
        'church_contact': church_contact_line(' · '),
        'church_siret': CHURCH_INFO['siret'],
        'church_rna': CHURCH_INFO['rna'],
        'church_motto': CHURCH_MOTTO,
        'city': getattr(settings, 'DOCUMENT_CITY', 'Cayenne'),
    }


def build_generated_document_context(doc, *, logo_path='', fonts=None, generated_on=None) -> dict:
    """Contexte partagé entre aperçu HTML et rendu PDF."""
    return {
        'doc': doc,
        'body_html_rendered': sanitize_generated_document_html(getattr(doc, 'body_html', '')),
        'logo_path': logo_path,
        'fonts': fonts if fonts is not None else font_sources(),
        'date_long': format_long_date(getattr(doc, 'document_date', None)),
        'generated_on': generated_on or timezone.now(),
        'theme': get_generated_document_theme(doc),
    }


def render_generated_document_pdf(doc) -> bytes:
    """Rend un GeneratedDocument en PDF (bytes)."""
    from weasyprint import HTML  # import local : weasyprint est lent à charger

    logo_path = Path(settings.BASE_DIR) / 'static' / 'images' / 'eebc-logo.png'
    logo_uri = logo_path.as_uri() if logo_path.exists() else ''

    html = render_to_string(
        'documents/generated/pdf_template.html',
        build_generated_document_context(doc, logo_path=logo_uri),
    )

    buf = BytesIO()
    HTML(string=html, base_url=str(settings.BASE_DIR)).write_pdf(target=buf)
    return buf.getvalue()

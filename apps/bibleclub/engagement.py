"""
Fiche d'engagement d'un enfant du club biblique.

Les parents signent une fiche papier de deux pages. On la conserve comme un
seul PDF : soit le PDF envoyé tel quel, soit les photos des pages assemblées.
"""
import uuid
from io import BytesIO

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from PIL import Image, ImageOps, UnidentifiedImageError

MAX_UPLOAD_SIZE = 15 * 1024 * 1024
# Une photo de téléphone dépasse souvent 4000 px : 2000 px suffisent pour lire
# la fiche et gardent le PDF léger.
MAX_IMAGE_SIDE = 2000
A4_HEIGHT_INCHES = 11.69
PDF_SIGNATURE = b'%PDF-'


def engagement_upload_to(instance, filename):
    # Nom aléatoire : le chemin de stockage ne doit pas révéler l'identité de l'enfant.
    return f'bibleclub/engagements/{uuid.uuid4().hex}.pdf'


def _is_pdf(upload):
    upload.seek(0)
    header = upload.read(len(PDF_SIGNATURE))
    upload.seek(0)
    return header == PDF_SIGNATURE


def _load_page_image(upload, page_number):
    try:
        image = ImageOps.exif_transpose(Image.open(upload))
        image = image.convert('RGB')
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError):
        raise ValidationError(
            f"Page {page_number} : fichier non reconnu. Envoyez un PDF ou une photo (JPG ou PNG)."
        )
    image.thumbnail((MAX_IMAGE_SIDE, MAX_IMAGE_SIDE))
    return image


def build_engagement_pdf(uploads):
    """
    Construit le PDF de la fiche à partir des fichiers envoyés, dans l'ordre
    des pages (les emplacements vides sont ignorés).

    Retourne un ContentFile, ou None si aucun fichier n'a été envoyé.
    """
    pages = [(number, upload) for number, upload in enumerate(uploads, start=1) if upload]
    if not pages:
        return None

    for number, upload in pages:
        if upload.size > MAX_UPLOAD_SIZE:
            raise ValidationError(f"Page {number} : le fichier dépasse 15 Mo.")

    if any(_is_pdf(upload) for _, upload in pages):
        if len(pages) > 1:
            raise ValidationError(
                "Un PDF doit contenir toute la fiche : n'ajoutez pas d'autre page avec lui."
            )
        return ContentFile(pages[0][1].read())

    images = [_load_page_image(upload, number) for number, upload in pages]
    # Résolution choisie pour que la page imprimée fasse la hauteur d'un A4.
    resolution = max(72.0, max(max(image.size) for image in images) / A4_HEIGHT_INCHES)
    buffer = BytesIO()
    images[0].save(
        buffer, 'PDF', save_all=True, append_images=images[1:], resolution=resolution, quality=85
    )
    return ContentFile(buffer.getvalue())

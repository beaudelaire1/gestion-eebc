"""
Consentement à la conservation des données de santé (allergies, notes médicales).

Ces données sont une catégorie particulière au sens de l'article 9 du RGPD.
Pour des enfants du club biblique et des jeunes, l'église ne peut les conserver
qu'avec l'accord explicite du responsable légal (ou du jeune majeur), et doit
pouvoir dire quand et par qui cet accord a été donné.

Le formulaire refuse donc d'enregistrer une allergie ou une note médicale tant
que l'accord n'est pas coché, et le date. La commande ``purge_health_data``
efface ces champs sur les fiches inactives au-delà de la durée de conservation.
"""
from django import forms
from django.core.exceptions import ValidationError
from django.utils import timezone

HEALTH_FIELDS = ('allergies', 'medical_notes')
CONSENT_YES = {'oui', 'yes', 'true', '1', 'vrai', 'x'}


def gate_imported_health_data(data, consent_value, consent_by, existing=None):
    """Applique la règle de consentement à une ligne d'import Excel.

    ``data`` est le dictionnaire de champs de la ligne, modifié sur place :
    - sans donnée de santé, rien ne change ;
    - si la fiche existante a déjà un accord enregistré, il couvre la mise à jour ;
    - si la ligne porte ``accord_sante=oui`` et ``accord_sante_par``, l'accord est
      horodaté ;
    - sinon les champs de santé sont retirés : la fiche est importée sans eux.

    Retourne l'avertissement à afficher dans le rapport d'import, ou ``None``.
    """
    present = [name for name in HEALTH_FIELDS if str(data.get(name) or '').strip()]
    if not present:
        return None
    if existing is not None and existing.health_consent_at:
        return None

    consent_given = str(consent_value or '').strip().lower() in CONSENT_YES
    consent_by = str(consent_by or '').strip()
    if consent_given and consent_by:
        data['health_consent_at'] = timezone.now()
        data['health_consent_by'] = consent_by[:200]
        return None

    for name in present:
        data.pop(name)
    if consent_given:
        reason = "indiquez qui a donné l'accord (colonne accord_sante_par)"
    else:
        reason = "accord du responsable légal absent (colonnes accord_sante et accord_sante_par)"
    return f"Allergies et notes médicales non importées : {reason}"


class HealthConsentFormMixin(forms.Form):
    """À combiner avec un ModelForm dont le modèle porte ``health_consent_at`` / ``_by``."""

    health_consent = forms.BooleanField(
        required=False,
        label="Le responsable légal accepte que ces informations de santé soient conservées",
        help_text=(
            "Uniquement pour la sécurité de l'enfant pendant les activités. "
            "Effacées automatiquement un an après la fin de l'inscription."
        ),
        widget=forms.CheckboxInput(attrs={'class': 'form-check-input'}),
    )
    health_consent_by = forms.CharField(
        required=False,
        max_length=200,
        label="Accord donné par",
        widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Nom du responsable légal'}),
    )

    def _has_existing_consent(self):
        instance = getattr(self, 'instance', None)
        return bool(instance and instance.pk and instance.health_consent_at)

    def clean_health_consent_fields(self, cleaned_data):
        has_health_data = any((cleaned_data.get(name) or '').strip() for name in HEALTH_FIELDS)
        if not has_health_data or self._has_existing_consent():
            return
        if not cleaned_data.get('health_consent'):
            self.add_error(
                'health_consent',
                ValidationError(
                    "Cochez l'accord du responsable légal pour enregistrer des informations de santé, "
                    "ou laissez ces champs vides."
                ),
            )
        elif not (cleaned_data.get('health_consent_by') or '').strip():
            self.add_error('health_consent_by', ValidationError("Indiquez qui a donné l'accord."))

    def apply_health_consent(self, instance):
        has_health_data = any((getattr(instance, name) or '').strip() for name in HEALTH_FIELDS)
        if has_health_data and not instance.health_consent_at and self.cleaned_data.get('health_consent'):
            instance.health_consent_at = timezone.now()
            instance.health_consent_by = (self.cleaned_data.get('health_consent_by') or '').strip()
        elif not has_health_data:
            # Plus aucune donnée de santé : l'accord n'a plus d'objet.
            instance.health_consent_at = None
            instance.health_consent_by = ''

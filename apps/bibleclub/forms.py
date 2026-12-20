import logging

from django import forms
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from .engagement import build_engagement_pdf
from .models import Child, BibleClass, AgeGroup
from apps.core.forms import make_field_searchable
from apps.core.health_consent import HealthConsentFormMixin
from apps.transport.models import DriverProfile

logger = logging.getLogger(__name__)


def _delete_engagement_file(name):
    storage = Child._meta.get_field('engagement_form').storage
    try:
        storage.delete(name)
    except Exception:
        logger.warning("Ancienne fiche d'engagement non supprimée du stockage : %s", name, exc_info=True)


class ChildForm(HealthConsentFormMixin, forms.ModelForm):
    """
    Formulaire pour créer/modifier un enfant du club biblique.
    """

    # Chaque page arrive soit de l'appareil photo, soit d'un fichier choisi :
    # les deux boutons du gabarit partagent le même nom de champ.
    engagement_page_1 = forms.FileField(required=False, label="Page 1 (ou PDF complet)")
    engagement_page_2 = forms.FileField(required=False, label="Page 2")
    engagement_remove = forms.BooleanField(
        required=False,
        label="Supprimer la fiche enregistrée",
        widget=forms.CheckboxInput(attrs={'class': 'form-check-input'}),
    )
    
    class Meta:
        model = Child
        fields = [
            'first_name', 'last_name', 'date_of_birth', 'gender', 'photo',
            'bible_class', 'father_name', 'father_phone', 'father_email',
            'mother_name', 'mother_phone', 'mother_email',
            'address', 'city', 'postal_code',
            'emergency_contact', 'emergency_phone', 'allergies', 'medical_notes',
            'needs_transport', 'pickup_address', 'assigned_driver', 'notes'
        ]
        
        widgets = {
            'first_name': forms.TextInput(attrs={
                'class': 'form-control',
                'placeholder': 'Prénom de l\'enfant'
            }),
            'last_name': forms.TextInput(attrs={
                'class': 'form-control',
                'placeholder': 'Nom de famille'
            }),
            'date_of_birth': forms.DateInput(format='%Y-%m-%d', attrs={
                'class': 'form-control',
                'type': 'date',
                'placeholder': ' '
            }),
            'gender': forms.Select(attrs={
                'class': 'form-select'
            }),
            'photo': forms.FileInput(attrs={
                'class': 'form-control',
                'accept': 'image/*'
            }),
            'bible_class': forms.Select(attrs={
                'class': 'form-select'
            }),
            'father_name': forms.TextInput(attrs={
                'class': 'form-control',
                'placeholder': 'Nom complet du père'
            }),
            'father_phone': forms.TextInput(attrs={
                'class': 'form-control',
                'placeholder': '0694123456'
            }),
            'father_email': forms.EmailInput(attrs={
                'class': 'form-control',
                'placeholder': 'email@exemple.com'
            }),
            'mother_name': forms.TextInput(attrs={
                'class': 'form-control',
                'placeholder': 'Nom complet de la mère'
            }),
            'mother_phone': forms.TextInput(attrs={
                'class': 'form-control',
                'placeholder': '0694123456'
            }),
            'mother_email': forms.EmailInput(attrs={
                'class': 'form-control',
                'placeholder': 'email@exemple.com'
            }),
            'address': forms.TextInput(attrs={
                'class': 'form-control',
                'placeholder': 'Adresse postale complète'
            }),
            'city': forms.TextInput(attrs={
                'class': 'form-control',
                'placeholder': 'Ville'
            }),
            'postal_code': forms.TextInput(attrs={
                'class': 'form-control',
                'placeholder': 'Code postal'
            }),
            'emergency_contact': forms.TextInput(attrs={
                'class': 'form-control',
                'placeholder': 'Nom du contact d\'urgence'
            }),
            'emergency_phone': forms.TextInput(attrs={
                'class': 'form-control',
                'placeholder': '0694123456'
            }),
            'allergies': forms.Textarea(attrs={
                'class': 'form-control',
                'rows': 3,
                'placeholder': 'Allergies connues...'
            }),
            'medical_notes': forms.Textarea(attrs={
                'class': 'form-control',
                'rows': 3,
                'placeholder': 'Notes médicales importantes...'
            }),
            'needs_transport': forms.CheckboxInput(attrs={
                'class': 'form-check-input'
            }),
            'pickup_address': forms.Textarea(attrs={
                'class': 'form-control',
                'rows': 2,
                'placeholder': 'Adresse de ramassage...'
            }),
            'assigned_driver': forms.Select(attrs={
                'class': 'form-select'
            }),
            'notes': forms.Textarea(attrs={
                'class': 'form-control',
                'rows': 3,
                'placeholder': 'Notes diverses...'
            })
        }
        
        labels = {
            'first_name': 'Prénom',
            'last_name': 'Nom',
            'date_of_birth': 'Date de naissance',
            'gender': 'Genre',
            'photo': 'Photo',
            'bible_class': 'Classe',
            'father_name': 'Nom du père',
            'father_phone': 'Téléphone du père',
            'father_email': 'Email du père',
            'mother_name': 'Nom de la mère',
            'mother_phone': 'Téléphone de la mère',
            'mother_email': 'Email de la mère',
            'address': 'Adresse postale',
            'city': 'Ville',
            'postal_code': 'Code postal',
            'emergency_contact': 'Contact d\'urgence',
            'emergency_phone': 'Téléphone d\'urgence',
            'allergies': 'Allergies',
            'medical_notes': 'Notes médicales',
            'needs_transport': 'Besoin de transport',
            'pickup_address': 'Adresse de ramassage',
            'assigned_driver': 'Chauffeur assigné',
            'notes': 'Notes'
        }
    
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # PDF de la fiche d'engagement, préparé par clean() et posé par save()
        self.engagement_pdf = None

        # Filtrer les classes actives + inclure la classe actuelle si inactive
        current_class = getattr(self.instance, 'bible_class', None) if self.instance and self.instance.pk else None
        qs = BibleClass.objects.filter(is_active=True)
        if current_class and not current_class.is_active:
            qs = (qs | BibleClass.objects.filter(pk=current_class.pk)).distinct()
        self.fields['bible_class'].queryset = qs
        self.fields['bible_class'].empty_label = "Sélectionner une classe"
        
        # Filtrer les chauffeurs actifs
        try:
            self.fields['assigned_driver'].queryset = DriverProfile.objects.filter(is_active=True)
            self.fields['assigned_driver'].empty_label = "Aucun chauffeur"
        except Exception:
            # Si le modèle DriverProfile n'existe pas encore
            self.fields['assigned_driver'].widget = forms.HiddenInput()
        
        make_field_searchable(
            self.fields.get('assigned_driver'), 'Rechercher un chauffeur…'
        )

        # Champs obligatoires
        required_fields = ['first_name', 'last_name', 'date_of_birth', 'gender']
        for field_name in required_fields:
            if field_name in self.fields:
                self.fields[field_name].required = True
                self.fields[field_name].widget.attrs['required'] = True
    
    def clean(self):
        cleaned_data = super().clean()
        self._clean_engagement_form(cleaned_data)
        self.clean_health_consent_fields(cleaned_data)

        # Au moins un parent (père ou mère) doit être renseigné avec nom + téléphone
        father_name = cleaned_data.get('father_name', '').strip()
        father_phone = cleaned_data.get('father_phone', '').strip()
        mother_name = cleaned_data.get('mother_name', '').strip()
        mother_phone = cleaned_data.get('mother_phone', '').strip()
        
        has_father = bool(father_name and father_phone)
        has_mother = bool(mother_name and mother_phone)
        
        if not has_father and not has_mother:
            raise ValidationError(
                "Veuillez renseigner au moins un parent (nom + téléphone du père ou de la mère)."
            )
        
        # Validation du transport
        needs_transport = cleaned_data.get('needs_transport')
        pickup_address = cleaned_data.get('pickup_address')
        
        if needs_transport and not pickup_address:
            raise ValidationError({
                'pickup_address': 'L\'adresse de ramassage est obligatoire si l\'enfant a besoin de transport.'
            })
        
        return cleaned_data

    def _clean_engagement_form(self, cleaned_data):
        try:
            self.engagement_pdf = build_engagement_pdf([
                cleaned_data.get('engagement_page_1'),
                cleaned_data.get('engagement_page_2'),
            ])
        except ValidationError as error:
            self.add_error('engagement_page_1', error)

    def _apply_engagement_form(self, instance):
        """Pose la nouvelle fiche ou retire l'actuelle ; retourne le nom du fichier remplacé."""
        if self.engagement_pdf is None and not self.cleaned_data.get('engagement_remove'):
            return None

        replaced_name = instance.engagement_form.name
        if self.engagement_pdf is not None:
            instance.engagement_form.save('fiche.pdf', self.engagement_pdf, save=False)
            instance.engagement_form_uploaded_at = timezone.now()
        else:
            instance.engagement_form = ''
            instance.engagement_form_uploaded_at = None
        return replaced_name

    def save(self, commit=True):
        instance = super().save(commit=False)
        
        # Assigner automatiquement à une classe selon l'âge si pas de classe sélectionnée
        if not instance.bible_class and instance.date_of_birth:
            age = instance.age
            age_group = AgeGroup.objects.filter(
                min_age__lte=age,
                max_age__gte=age
            ).first()
            
            if age_group:
                bible_class = BibleClass.objects.filter(
                    age_group=age_group,
                    is_active=True
                ).first()
                
                if bible_class:
                    instance.bible_class = bible_class

        replaced_engagement = self._apply_engagement_form(instance)
        self.apply_health_consent(instance)

        if commit:
            instance.save()
            if replaced_engagement:
                transaction.on_commit(lambda: _delete_engagement_file(replaced_engagement))

        return instance


class ChildSearchForm(forms.Form):
    """
    Formulaire de recherche pour les enfants.
    """
    search = forms.CharField(
        required=False,
        widget=forms.TextInput(attrs={
            'class': 'form-control',
            'placeholder': 'Nom, prénom ou nom des parents...'
        })
    )
    
    bible_class = forms.ModelChoiceField(
        queryset=BibleClass.objects.filter(is_active=True),
        required=False,
        empty_label="Toutes les classes",
        widget=forms.Select(attrs={
            'class': 'form-select'
        })
    )
    
    needs_transport = forms.ChoiceField(
        choices=[
            ('', 'Tous'),
            ('yes', 'Avec transport'),
            ('no', 'Sans transport')
        ],
        required=False,
        widget=forms.Select(attrs={
            'class': 'form-select'
        })
    )
    
    is_active = forms.ChoiceField(
        choices=[
            ('', 'Tous'),
            ('yes', 'Actifs'),
            ('no', 'Inactifs')
        ],
        required=False,
        widget=forms.Select(attrs={
            'class': 'form-select'
        })
    )
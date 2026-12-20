"""
Efface les données de santé des fiches inactives au-delà de la durée de conservation.

Allergies et notes médicales ne servent qu'à la sécurité de l'enfant ou du jeune
pendant les activités. Une fois l'inscription terminée (fiche inactive), elles
n'ont plus de finalité : le RGPD impose de ne pas les garder « au cas où ».

À planifier dans Coolify (Scheduled Task, mensuelle) :
    python manage.py purge_health_data

Usage :
    python manage.py purge_health_data --dry-run
    python manage.py purge_health_data --months 12
"""
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.db.models import Q
from django.utils import timezone

from apps.bibleclub.models import Child
from apps.core.models import AuditLog
from apps.young.models import YoungMember


class Command(BaseCommand):
    help = "Efface allergies et notes médicales des fiches inactives depuis plus de N mois."

    def add_arguments(self, parser):
        parser.add_argument('--months', type=int, default=12, help='Durée de conservation après fin d\'inscription (défaut 12).')
        parser.add_argument('--dry-run', action='store_true', help='Compter sans effacer.')

    def handle(self, *args, **options):
        cutoff = timezone.now() - timedelta(days=30 * options['months'])
        has_health = ~Q(allergies='') | ~Q(medical_notes='')
        total = 0
        for model in (Child, YoungMember):
            queryset = model.objects.filter(has_health, is_active=False, updated_at__lt=cutoff)
            count = queryset.count()
            total += count
            label = model._meta.verbose_name_plural
            if options['dry_run']:
                self.stdout.write(f'{label} : {count} fiche(s) à purger')
                continue
            # update() ne touche pas updated_at : la date de fin d'activité reste lisible.
            queryset.update(allergies='', medical_notes='', health_consent_at=None, health_consent_by='')
            self.stdout.write(f'{label} : {count} fiche(s) purgée(s)')

        if not options['dry_run'] and total:
            AuditLog.log(
                action=AuditLog.Action.DELETE,
                model_name='health_data',
                object_repr=f'Purge données de santé ({total} fiche(s), conservation {options["months"]} mois)',
            )
        self.stdout.write(self.style.SUCCESS(f'Total : {total}'))

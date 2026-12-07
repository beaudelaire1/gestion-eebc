"""Garantit la présence d'un compte administrateur après chaque déploiement.

Une base fraîche ne contient aucun utilisateur : personne ne peut se connecter,
pas même pour créer le premier compte. Cette commande comble ce vide à partir
de variables d'environnement, de façon idempotente.

Principe de prudence retenu : le mot de passe d'un compte existant n'est JAMAIS
réécrit silencieusement. Un déploiement qui réinitialiserait le mot de passe de
l'administrateur à chaque passage transformerait les variables d'environnement
en porte dérobée permanente — quiconque les lit détiendrait le compte pour
toujours, et une rotation faite depuis l'application serait annulée au
redéploiement suivant. La réinitialisation existe, mais elle doit être demandée
explicitement et ponctuellement.
"""

import os

from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

User = get_user_model()

LONGUEUR_MINIMALE = 12


def _env(nom, defaut=""):
    return os.environ.get(nom, defaut).strip()


class Command(BaseCommand):
    help = (
        "Crée le compte administrateur s'il est absent, à partir des variables "
        "DJANGO_SUPERUSER_USERNAME, DJANGO_SUPERUSER_EMAIL et "
        "DJANGO_SUPERUSER_PASSWORD. Sans effet si le compte existe déjà."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--force-password",
            action="store_true",
            help=(
                "Réécrit le mot de passe d'un compte existant. À n'utiliser "
                "que pour reprendre la main sur un compte dont le mot de passe "
                "est perdu, jamais en routine."
            ),
        )

    def handle(self, *args, **options):
        username = _env("DJANGO_SUPERUSER_USERNAME")
        password = _env("DJANGO_SUPERUSER_PASSWORD")
        email = _env("DJANGO_SUPERUSER_EMAIL")

        # Un déploiement sans ces variables reste valide : la commande ne doit
        # pas faire échouer `migrate` parce que l'amorçage n'est pas configuré.
        if not username or not password:
            self.stdout.write(
                "ensure_admin: DJANGO_SUPERUSER_USERNAME ou "
                "DJANGO_SUPERUSER_PASSWORD absent, amorçage ignoré."
            )
            return

        if len(password) < LONGUEUR_MINIMALE:
            raise CommandError(
                "ensure_admin: DJANGO_SUPERUSER_PASSWORD fait moins de "
                f"{LONGUEUR_MINIMALE} caractères. Ce compte administre un site "
                "exposé publiquement."
            )

        with transaction.atomic():
            utilisateur = User.objects.filter(username=username).first()
            if utilisateur is None:
                self._creer(username, email, password)
            else:
                self._rafraichir(
                    utilisateur, password, options.get("force_password", False)
                )

    def _valider(self, password, utilisateur=None):
        try:
            validate_password(password, user=utilisateur)
        except ValidationError as exc:
            raise CommandError(
                "ensure_admin: mot de passe refusé par les validateurs du "
                "projet : " + " ".join(exc.messages)
            ) from exc

    def _creer(self, username, email, password):
        self._valider(password)
        utilisateur = User.objects.create_superuser(
            username=username, email=email, password=password
        )
        # Le mot de passe a transité par une variable d'environnement, lisible
        # dans l'interface de déploiement et dans `docker inspect`. Il doit donc
        # être changé dès la première connexion.
        utilisateur.must_change_password = True
        utilisateur.save(update_fields=["must_change_password"])
        self.stdout.write(
            self.style.SUCCESS(
                f"ensure_admin: compte '{username}' créé. Changement de mot de "
                "passe exigé à la première connexion."
            )
        )

    def _rafraichir(self, utilisateur, password, forcer):
        """Rétablit les attributs d'administration sans toucher au secret."""
        retablis = [
            attribut
            for attribut in ("is_active", "is_staff", "is_superuser")
            if not getattr(utilisateur, attribut)
        ]
        for attribut in retablis:
            setattr(utilisateur, attribut, True)

        if forcer:
            self._valider(password, utilisateur)
            utilisateur.set_password(password)
            utilisateur.must_change_password = True
            retablis.append("mot de passe")

        if not retablis:
            self.stdout.write(
                f"ensure_admin: compte '{utilisateur.username}' déjà présent "
                "et actif, aucune modification."
            )
            return

        utilisateur.save()
        self.stdout.write(
            self.style.WARNING(
                f"ensure_admin: compte '{utilisateur.username}' déjà présent, "
                f"rétabli : {', '.join(retablis)}."
            )
        )

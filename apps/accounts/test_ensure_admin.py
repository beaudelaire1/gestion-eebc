"""Tests de la commande d'amorçage du compte administrateur.

L'enjeu principal n'est pas la création — c'est la garantie qu'un redéploiement
ne réécrit pas le mot de passe d'un compte existant, ce qui ferait des variables
d'environnement une porte dérobée permanente.
"""

from unittest import mock

import pytest
from django.contrib.auth import get_user_model
from django.core.management import CommandError, call_command

User = get_user_model()

ENV = {
    "DJANGO_SUPERUSER_USERNAME": "admin_eebc",
    "DJANGO_SUPERUSER_EMAIL": "admin@eglise-ebc.org",
    "DJANGO_SUPERUSER_PASSWORD": "Pq7xM2vLw9Td4Rn6",
}


@pytest.mark.django_db
def test_cree_le_compte_quand_la_base_est_vide():
    with mock.patch.dict("os.environ", ENV, clear=False):
        call_command("ensure_admin")

    utilisateur = User.objects.get(username="admin_eebc")
    assert utilisateur.is_superuser
    assert utilisateur.is_staff
    assert utilisateur.email == "admin@eglise-ebc.org"
    # Le mot de passe a transité par l'environnement : il doit être changé.
    assert utilisateur.must_change_password


@pytest.mark.django_db
def test_ne_reecrit_pas_le_mot_de_passe_d_un_compte_existant():
    User.objects.create_superuser(
        username="admin_eebc",
        email="admin@eglise-ebc.org",
        password="MotDePasseChoisiParLHumain1",
    )

    with mock.patch.dict("os.environ", ENV, clear=False):
        call_command("ensure_admin")

    utilisateur = User.objects.get(username="admin_eebc")
    assert utilisateur.check_password("MotDePasseChoisiParLHumain1")
    assert not utilisateur.check_password(ENV["DJANGO_SUPERUSER_PASSWORD"])


@pytest.mark.django_db
def test_reecrit_le_mot_de_passe_seulement_sur_demande_explicite():
    User.objects.create_superuser(
        username="admin_eebc",
        email="admin@eglise-ebc.org",
        password="MotDePasseChoisiParLHumain1",
    )

    with mock.patch.dict("os.environ", ENV, clear=False):
        call_command("ensure_admin", "--force-password")

    utilisateur = User.objects.get(username="admin_eebc")
    assert utilisateur.check_password(ENV["DJANGO_SUPERUSER_PASSWORD"])
    assert utilisateur.must_change_password


@pytest.mark.django_db
def test_retablit_un_compte_desactive_sans_toucher_au_mot_de_passe():
    utilisateur = User.objects.create_superuser(
        username="admin_eebc",
        email="admin@eglise-ebc.org",
        password="MotDePasseChoisiParLHumain1",
    )
    utilisateur.is_active = False
    utilisateur.is_superuser = False
    utilisateur.is_staff = False
    utilisateur.save()

    with mock.patch.dict("os.environ", ENV, clear=False):
        call_command("ensure_admin")

    utilisateur.refresh_from_db()
    assert utilisateur.is_active
    assert utilisateur.is_staff
    assert utilisateur.is_superuser
    assert utilisateur.check_password("MotDePasseChoisiParLHumain1")


@pytest.mark.django_db
def test_sans_variables_la_commande_ne_fait_rien():
    vide = {"DJANGO_SUPERUSER_USERNAME": "", "DJANGO_SUPERUSER_PASSWORD": ""}
    with mock.patch.dict("os.environ", vide, clear=False):
        call_command("ensure_admin")

    assert not User.objects.exists()


@pytest.mark.django_db
def test_refuse_un_mot_de_passe_trop_court():
    court = dict(ENV, DJANGO_SUPERUSER_PASSWORD="court123")
    with mock.patch.dict("os.environ", court, clear=False):
        with pytest.raises(CommandError, match="moins de 12"):
            call_command("ensure_admin")

    assert not User.objects.exists()

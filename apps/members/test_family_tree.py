"""Tests de l'arbre généalogique affiché sur la fiche famille."""

import pytest
from django.urls import reverse

from apps.core.models import Family, FamilyRelationship
from apps.members import family_tree
from apps.members.family_tree import build_family_tree
from apps.members.models import Member
from test_factories import UserFactory

pytestmark = pytest.mark.django_db


def _member(family, first, role, gender='', dob=None):
    return Member.objects.create(
        first_name=first, last_name='FOYER', family=family,
        family_role=role, gender=gender, status='actif', date_of_birth=dob,
    )


def _parent_of(parent, child):
    return FamilyRelationship.objects.create(
        from_member=parent, to_member=child,
        relationship_type=FamilyRelationship.RelationType.PARENT,
    )


def _spouse_of(one, other):
    return FamilyRelationship.objects.create(
        from_member=one, to_member=other,
        relationship_type=FamilyRelationship.RelationType.SPOUSE,
    )


def _labels(tree):
    """Le nom de chaque rangée, de la plus ancienne à la plus jeune."""
    return [level['label'] for level in tree['levels']]


def _level(tree, label):
    return next(lv for lv in tree['levels'] if lv['label'] == label)


def _level_members(tree, label):
    return [m for group in _level(tree, label)['groups'] for m in group['members']]


def _captions(tree):
    return [g['caption'] for lv in tree['levels'] for g in lv['groups']]


def _names(members):
    return [m.first_name for m in members]


def test_tree_stacks_three_generations():
    """Grands-parents en haut, couple au milieu, enfants en bas."""
    family = Family.objects.create(name='Complet')
    _member(family, 'Pierre', 'PARENT', 'M')
    _member(family, 'Jean', 'HEAD', 'M')
    _member(family, 'Marie', 'SPOUSE', 'F')
    _member(family, 'Luc', 'CHILD', 'M')
    _member(family, 'Anna', 'CHILD', 'F')
    _member(family, 'Tante', 'OTHER')

    tree = build_family_tree(family.members.all())

    assert _names(_level_members(tree, 'Grands-parents')) == ['Pierre']
    assert _names(tree['couple']) == ['Jean', 'Marie']
    assert set(_names(tree['children'])) == {'Luc', 'Anna'}
    assert _names(tree['others']) == ['Tante']
    assert _labels(tree) == ['Grands-parents', 'Parents', 'Enfants']
    assert tree['has_any'] is True


def test_couple_puts_the_father_on_the_left():
    """L'ordre de saisie ne décide pas de la place : le genre le fait."""
    family = Family.objects.create(name='Ordre')
    _member(family, 'Marie', 'HEAD', 'F')
    _member(family, 'Jean', 'SPOUSE', 'M')
    _member(family, 'Luc', 'CHILD', 'M')

    tree = build_family_tree(family.members.all())

    assert _names(tree['couple']) == ['Jean', 'Marie']
    assert [m.tree_label for m in tree['couple']] == ['Père', 'Mère']


def test_ascendants_are_grandparents_only_when_children_exist():
    """Sans génération en dessous, un ascendant reste un parent."""
    family = Family.objects.create(name='Sans enfant')
    _member(family, 'Pierre', 'PARENT', 'M')
    _member(family, 'Jean', 'HEAD', 'M')

    tree = build_family_tree(family.members.all())

    # La rangée du couple n'est pas celle des enfants : l'annoncer ainsi
    # tromperait un lecteur d'écran, seul destinataire de ce titre.
    assert _labels(tree) == ['Parents', 'Foyer']
    assert [m.tree_label for m in _level_members(tree, 'Parents')] == ['Parent']
    assert tree['children'] == []


def test_a_single_parent_leaves_no_hole_above_the_children():
    family = Family.objects.create(name='Parent seul')
    _member(family, 'Marie', 'HEAD', 'F')
    _member(family, 'Luc', 'CHILD', 'M')
    _member(family, 'Anna', 'CHILD', 'F')

    tree = build_family_tree(family.members.all())

    # Le niveau des grands-parents n'existe pas : il n'est pas rendu.
    assert _labels(tree) == ['Parents', 'Enfants']
    assert _names(tree['couple']) == ['Marie']
    assert [m.tree_label for m in tree['couple']] == ['Mère']
    # Sans date de naissance, la fratrie se range par prénom.
    assert _names(tree['children']) == ['Anna', 'Luc']


def test_siblings_stay_on_one_level():
    family = Family.objects.create(name='Fratrie')
    _member(family, 'Jean', 'HEAD', 'M')
    for first in ('Luc', 'Anna', 'Paul', 'Eve'):
        _member(family, first, 'CHILD')

    tree = build_family_tree(family.members.all())

    # Les quatre enfants, chacun une fois : un compte seul laisserait
    # passer un doublon qui masque une absence.
    assert sorted(_names(tree['children'])) == ['Anna', 'Eve', 'Luc', 'Paul']
    assert {m.tree_label for m in tree['children']} == {'Enfant'}


def test_grandparents_split_by_side_when_the_link_is_recorded():
    """Deux couples d'ascendants, chacun rattaché à son enfant."""
    family = Family.objects.create(name='Deux cotes')
    father = _member(family, 'Jean', 'HEAD', 'M')
    mother = _member(family, 'Marie', 'SPOUSE', 'F')
    _member(family, 'Luc', 'CHILD', 'M')
    paternal = _member(family, 'Pierre', 'PARENT', 'M')
    maternal = _member(family, 'Jeanne', 'PARENT', 'F')
    FamilyRelationship.objects.create(
        from_member=paternal, to_member=father,
        relationship_type=FamilyRelationship.RelationType.PARENT,
    )
    # Le lien inverse (« Marie est l'enfant de Jeanne ») se lit aussi.
    FamilyRelationship.objects.create(
        from_member=mother, to_member=maternal,
        relationship_type=FamilyRelationship.RelationType.CHILD,
    )

    tree = build_family_tree(family.members.all())

    groups = _level(tree, 'Grands-parents')['groups']
    captions = [group['caption'] for group in groups]
    assert captions == ['Grands-parents de Jean', 'Grands-parents de Marie']
    assert _names(groups[0]['members']) == ['Pierre']
    assert _names(groups[1]['members']) == ['Jeanne']


def test_ascendants_without_a_recorded_side_stay_in_one_group():
    family = Family.objects.create(name='Cote inconnu')
    _member(family, 'Jean', 'HEAD', 'M')
    _member(family, 'Pierre', 'PARENT', 'M')
    _member(family, 'Jeanne', 'PARENT', 'F')

    tree = build_family_tree(family.members.all())

    groups = _level(tree, 'Parents')['groups']
    assert len(groups) == 1
    assert groups[0]['caption'] == ''
    assert _names(groups[0]['members']) == ['Pierre', 'Jeanne']


def test_tree_anchors_on_a_member_when_no_head_is_designated():
    """Sans ancrage, un foyer n'afficherait que des enfants suspendus."""
    family = Family.objects.create(name='Sans chef')
    _member(family, 'Adulte', 'OTHER')
    _member(family, 'Enfant', 'CHILD')

    tree = build_family_tree(family.members.all())

    assert _names(tree['couple']) == ['Adulte']
    assert _names(tree['children']) == ['Enfant']
    # Le membre promu ne doit pas apparaître deux fois.
    assert tree['others'] == []


def test_tree_keeps_a_designated_spouse_as_the_anchor():
    family = Family.objects.create(name='Conjoint seul')
    _member(family, 'Margarette', 'SPOUSE', 'F')
    _member(family, 'Maelys', 'CHILD', 'F')
    _member(family, 'Invite', 'OTHER')

    tree = build_family_tree(family.members.all())

    assert _names(tree['couple']) == ['Margarette']
    # L'ancrage de secours ne se déclenche que faute de couple.
    assert _names(tree['others']) == ['Invite']


def test_tree_is_absent_for_an_empty_family():
    family = Family.objects.create(name='Vide')

    tree = build_family_tree(family.members.all())

    assert tree['has_any'] is False
    assert tree['levels'] == []


# ---------------------------------------------------------------------------
# Autant de générations que la parenté en déclare
# ---------------------------------------------------------------------------

def test_tree_climbs_and_descends_beyond_three_generations():
    """Cinq rangées : le nombre de générations n'est pas fixé d'avance."""
    family = Family.objects.create(name='Cinq generations')
    pere = _member(family, 'Elie', 'HEAD', 'M', '1980-01-09')
    _member(family, 'Nadege', 'SPOUSE', 'F', '1983-04-25')
    grand_pere = _member(family, 'Osias', 'PARENT', 'M', '1950-02-14')
    aine = _member(family, 'Steevy', 'CHILD', 'M', '2005-06-12')
    _parent_of(grand_pere, pere)

    # Deux générations de plus, saisies hors du foyer.
    arriere = Member.objects.create(
        first_name='Prevost', last_name='FOYER', gender='M', status='actif',
        date_of_birth='1922-08-01',
    )
    petite_fille = Member.objects.create(
        first_name='Kayliah', last_name='FOYER', gender='F', status='actif',
        date_of_birth='2026-01-04',
    )
    _parent_of(arriere, grand_pere)
    _parent_of(aine, petite_fille)

    tree = build_family_tree(family.members.all())

    assert _labels(tree) == [
        'Arrière-grands-parents', 'Grands-parents', 'Parents', 'Enfants',
        'Petits-enfants',
    ]
    assert _names(_level_members(tree, 'Arrière-grands-parents')) == ['Prevost']
    assert _names(_level_members(tree, 'Petits-enfants')) == ['Kayliah']
    assert [m.tree_label for m in _level_members(tree, 'Petits-enfants')] == [
        'Petite-fille'
    ]


def test_a_generation_is_named_even_beyond_the_known_terms():
    """Au-delà des arrière-arrière-grands-parents, la rangée se compte."""
    family = Family.objects.create(name='Lignee longue')
    ancetre = _member(family, 'Souche', 'HEAD', 'M')
    _member(family, 'Benjamin', 'CHILD', 'M')
    for rang in range(5):
        ascendant = Member.objects.create(
            first_name=f'Aieul{rang}', last_name='FOYER', status='actif',
        )
        _parent_of(ascendant, ancetre)
        ancetre = ascendant

    tree = build_family_tree(family.members.all())

    assert _labels(tree)[0] == 'Ascendants (6 générations)'
    assert len(tree['levels']) == 7


def test_a_circular_link_does_not_loop_forever():
    """Une saisie incohérente ne doit pas faire tourner la page en rond."""
    family = Family.objects.create(name='Boucle')
    un = _member(family, 'Un', 'HEAD', 'M')
    deux = _member(family, 'Deux', 'CHILD', 'M')
    _parent_of(un, deux)
    _parent_of(deux, un)

    tree = build_family_tree(family.members.all())

    assert _names(tree['couple']) == ['Un']
    assert _names(tree['children']) == ['Deux']


def test_a_bond_is_drawn_between_two_people_only():
    """À trois, la rangée marierait des gens dont rien ne le dit."""
    family = Family.objects.create(name='Trois ascendants')
    _member(family, 'Jean', 'HEAD', 'M')
    _member(family, 'Luc', 'CHILD', 'M')
    for first in ('Pierre', 'Jeanne', 'Odette'):
        _member(family, first, 'PARENT')

    tree = build_family_tree(family.members.all())

    groupe = _level(tree, 'Grands-parents')['groups'][0]
    assert len(groupe['members']) == 3
    assert groupe['bonded'] is False
    assert _level(tree, 'Parents')['groups'][0]['bonded'] is False


def test_a_relative_pulled_in_by_a_link_is_not_married_to_the_couple():
    """Le frère du chef de famille se tient à côté, pas en couple avec lui."""
    family = Family.objects.create(name='Frere du chef')
    chef = _member(family, 'Jean', 'HEAD', 'M')
    _member(family, 'Marie', 'SPOUSE', 'F')
    _member(family, 'Luc', 'CHILD', 'M')
    grand_pere = _member(family, 'Pierre', 'PARENT', 'M')
    _parent_of(grand_pere, chef)
    frere = Member.objects.create(
        first_name='Fritz', last_name='FOYER', gender='M', status='actif',
    )
    _parent_of(grand_pere, frere)

    groups = _level(build_family_tree(family.members.all()), 'Parents')['groups']

    foyer = next(g for g in groups if _names(g['members']) == ['Jean', 'Marie'])
    assert foyer['bonded'] is True
    a_cote = next(g for g in groups if _names(g['members']) == ['Fritz'])
    assert a_cote['bonded'] is False


def test_a_member_lifted_into_a_generation_leaves_the_aside():
    """Sinon la même personne est dessinée deux fois sur la page."""
    family = Family.objects.create(name='Double affichage')
    chef = _member(family, 'Jean', 'HEAD', 'M')
    _member(family, 'Luc', 'CHILD', 'M')
    sans_role = _member(family, 'Odette', 'OTHER', 'F')
    _parent_of(sans_role, chef)

    tree = build_family_tree(family.members.all())

    assert _names(_level_members(tree, 'Grands-parents')) == ['Odette']
    assert tree['others'] == []


def test_a_single_relative_cannot_blow_past_the_member_cap(monkeypatch):
    """Le plafond vaut aussi à l'intérieur d'une vague."""
    monkeypatch.setattr(family_tree, 'MAX_TREE_MEMBERS', 4)
    family = Family.objects.create(name='Tres relie')
    chef = _member(family, 'Jean', 'HEAD', 'M')
    for rang in range(10):
        enfant = Member.objects.create(
            first_name=f'Enfant{rang}', last_name='FOYER', status='actif',
        )
        _parent_of(chef, enfant)

    tree = build_family_tree(family.members.all())

    place = [m for level in tree['levels'] for m in _level(tree, level['label'])['groups'][0]['members']]
    assert len(place) <= 4
    assert len(_level_members(tree, 'Enfants')) == 3


def _four_generations_inside_the_household():
    """Quatre générations dont l'aïeul est rattaché au foyer.

    `Member.FamilyRole` n'a pas de terme pour un arrière-grand-parent : le
    secrétariat n'a d'autre choix que « Parent » pour les deux ascendants.
    """
    family = Family.objects.create(name='Aieul au foyer')
    aieul = _member(family, 'Theophile', 'PARENT', 'M')
    grand_pere = _member(family, 'Gabriel', 'PARENT', 'M')
    chef = _member(family, 'Jonas', 'HEAD', 'M')
    mere = _member(family, 'Sarah', 'SPOUSE', 'F')
    enfant = _member(family, 'Noe', 'CHILD', 'M')
    _parent_of(aieul, grand_pere)
    _parent_of(grand_pere, chef)
    _parent_of(chef, enfant)
    _parent_of(mere, enfant)
    _spouse_of(chef, mere)
    return family, aieul


def test_a_forebear_of_the_household_is_not_flattened_onto_their_child():
    """Le lien de parenté a le dernier mot sur le rôle du foyer.

    Sans cela, Theophile reste collé à la rangée de Gabriel alors que le
    lien dit qu'il est au-dessus — et il ouvre un « Côté non précisé » à
    côté des vrais grands-parents, faute d'enfant à sa hauteur.
    """
    family, _ = _four_generations_inside_the_household()

    tree = build_family_tree(family.members.all())

    assert _labels(tree) == [
        'Arrière-grands-parents', 'Grands-parents', 'Parents', 'Enfants',
    ]
    assert _names(_level_members(tree, 'Arrière-grands-parents')) == ['Theophile']
    assert _names(_level_members(tree, 'Grands-parents')) == ['Gabriel']
    assert 'Côté non précisé' not in _captions(tree)


def test_a_forebear_lifted_by_a_link_takes_their_spouse_along():
    """Corriger le père sans la mère couperait le couple en deux rangées."""
    family, aieul = _four_generations_inside_the_household()
    aieule = _member(family, 'Victoire', 'PARENT', 'F')
    _spouse_of(aieul, aieule)

    tree = build_family_tree(family.members.all())

    groupes = _level(tree, 'Arrière-grands-parents')['groups']
    assert len(groupes) == 1
    # Victoire n'a aucun lien de parenté saisi : elle suit tout de même son
    # conjoint, de son côté, plutôt que de rester une génération plus bas.
    assert _names(groupes[0]['members']) == ['Theophile', 'Victoire']
    assert groupes[0]['bonded'] is True
    assert groupes[0]['caption'] == 'Arrière-grands-parents de Gabriel'


def test_a_household_role_still_places_a_forebear_without_any_link():
    """Sans lien saisi, le rôle du foyer reste la seule source."""
    family = Family.objects.create(name='Sans lien')
    _member(family, 'Theophile', 'PARENT', 'M')
    _member(family, 'Gabriel', 'PARENT', 'M')
    _member(family, 'Jonas', 'HEAD', 'M')
    _member(family, 'Noe', 'CHILD', 'M')

    tree = build_family_tree(family.members.all())

    assert _labels(tree) == ['Grands-parents', 'Parents', 'Enfants']
    assert _names(_level_members(tree, 'Grands-parents')) == [
        'Gabriel', 'Theophile',
    ]


def test_the_side_caption_elides_before_a_vowel():
    """« Grands-parents d'Esther », pas « de Esther »."""
    family = Family.objects.create(name='Elision')
    mere = _member(family, 'Esther', 'HEAD', 'F')
    _member(family, 'Luc', 'CHILD', 'M')
    grand_pere = _member(family, 'Pierre', 'PARENT', 'M')
    _parent_of(grand_pere, mere)

    tree = build_family_tree(family.members.all())

    assert _level(tree, 'Grands-parents')['groups'][0]['caption'] == (
        "Grands-parents d'Esther"
    )


def test_a_grandparent_link_counts_for_two_generations():
    """Un lien de grand-parent vaut deux rangées, pas une.

    Les deux personnes appartiennent au foyer, donc aucune n'est
    « découverte » par l'expansion : c'est au réglage des générations de
    tenir compte de l'écart que le lien déclare.
    """
    family = Family.objects.create(name='Lien grand-parent')
    chef = _member(family, 'Jonas', 'HEAD', 'M')
    _member(family, 'Noe', 'CHILD', 'M')
    aieul = _member(family, 'Theophile', 'PARENT', 'M')
    FamilyRelationship.objects.create(
        from_member=aieul, to_member=chef,
        relationship_type=FamilyRelationship.RelationType.GRANDPARENT,
    )

    tree = build_family_tree(family.members.all())

    # La rangée des grands-parents n'existe pas : personne n'y est, et une
    # rangée vide ne se dessine pas.
    assert _labels(tree) == ['Arrière-grands-parents', 'Parents', 'Enfants']
    assert _names(_level_members(tree, 'Arrière-grands-parents')) == ['Theophile']


def test_a_spouse_link_contradicted_by_parentage_is_ignored():
    """Marié et parent de la même personne : la parenté garde la main.

    Les deux contraintes s'excluent — l'une veut la même rangée, l'autre une
    rangée d'écart — et se feraient descendre l'une l'autre sans fin, jusqu'à
    vider la rangée du foyer.
    """
    family = Family.objects.create(name='Saisie contradictoire')
    chef = _member(family, 'Jonas', 'HEAD', 'M')
    enfant = _member(family, 'Noe', 'CHILD', 'M')
    _parent_of(chef, enfant)
    # Le couple (from, to) est unique en base : le lien contradictoire se
    # saisit donc dans l'autre sens, ce qui ne change rien à la contradiction.
    _spouse_of(enfant, chef)

    tree = build_family_tree(family.members.all())

    assert _names(tree['couple']) == ['Jonas']
    assert _names(tree['children']) == ['Noe']


def test_an_ascendant_married_on_two_sides_keeps_no_side():
    """Deux conjoints de côtés différents ne tranchent rien."""
    family = Family.objects.create(name='Marie des deux cotes')
    pere = _member(family, 'Jonas', 'HEAD', 'M')
    mere = _member(family, 'Sarah', 'SPOUSE', 'F')
    _member(family, 'Noe', 'CHILD', 'M')
    paternel = _member(family, 'Gabriel', 'PARENT', 'M')
    maternel = _member(family, 'Ruth', 'PARENT', 'F')
    ambigue = _member(family, 'Odette', 'PARENT', 'F')
    _parent_of(paternel, pere)
    _parent_of(maternel, mere)
    _spouse_of(ambigue, paternel)
    _spouse_of(ambigue, maternel)

    tree = build_family_tree(family.members.all())

    sans_cote = next(
        g for g in _level(tree, 'Grands-parents')['groups']
        if g['caption'] == 'Côté non précisé'
    )
    assert _names(sans_cote['members']) == ['Odette']


def test_a_deep_lineage_does_not_exhaust_the_stack():
    """Le parcours est itératif : rien ne borne la taille d'un foyer.

    Le plafond `MAX_TREE_MEMBERS` ne protège que l'expansion par les liens ;
    les membres du foyer, eux, sont tous placés. Une lignée profonde ne doit
    donc pas rendre un 500 sur la fiche famille.
    """
    depth = 5000
    levels = {rang: 0 for rang in range(depth)}
    ascendance = {rang: [(rang + 1, 1)] for rang in range(depth - 1)}

    family_tree._lift_above_descendants(levels, ascendance)

    assert levels[depth - 1] == 0
    assert levels[0] == -(depth - 1)


# ---------------------------------------------------------------------------
# Accès : l'arbre ne doit pas ouvrir les données familiales plus largement
# que la fiche famille elle-même.
# ---------------------------------------------------------------------------

def _family_with_tree():
    family = Family.objects.create(name='Affichee')
    _member(family, 'Jean', 'HEAD', 'M')
    _member(family, 'Marie', 'SPOUSE', 'F')
    _member(family, 'Luc', 'CHILD', 'M')
    _member(family, 'Pierre', 'PARENT', 'M')
    return family


@pytest.mark.parametrize('role', ['admin', 'secretariat', 'encadrant'])
def test_family_page_renders_the_tree_for_allowed_roles(client, role):
    family = _family_with_tree()
    client.force_login(UserFactory(role=role))

    response = client.get(reverse('members:family_detail', args=[family.pk]))
    body = response.content.decode('utf-8')

    assert response.status_code == 200
    assert 'Arbre généalogique' in body
    # Les places sont écrites : le tracé seul ne dit rien à un lecteur d'écran.
    for label in ('Grands-parents', 'Grand-père', 'Père', 'Mère', 'Enfant'):
        assert label in body


@pytest.mark.parametrize('role', ['membre', 'finance', 'moniteur'])
def test_family_tree_stays_closed_to_other_roles(client, role):
    family = _family_with_tree()
    client.force_login(UserFactory(role=role))

    response = client.get(reverse('members:family_detail', args=[family.pk]))

    # Le refus prend deux formes selon le rôle : redirection par
    # @role_required, 403 par OrdinaryMemberAccessMiddleware pour un simple
    # membre. Dans les deux cas, aucun nom du foyer ne sort.
    assert response.status_code in (302, 403)
    body = response.content.decode('utf-8')
    assert 'Arbre' not in body
    assert 'FOYER' not in body


def test_family_tree_requires_a_login(client):
    family = _family_with_tree()

    response = client.get(reverse('members:family_detail', args=[family.pk]))

    assert response.status_code == 302
    assert '/login' in response['Location']

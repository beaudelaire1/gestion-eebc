"""Construction de l'arbre généalogique affiché sur la fiche famille.

L'arbre n'est pas limité à trois rangées. Il part du foyer, puis remonte et
descend la parenté tant que des liens existent : arrière-grands-parents,
petits-enfants, et au-delà. Deux sources, pas une :

- `Member.family_role` situe les membres du foyer les uns par rapport aux
  autres (PARENT, HEAD/SPOUSE, CHILD). C'est la donnée réellement renseignée
  aujourd'hui, et elle suffit à dessiner trois générations.
- `core.FamilyRelationship` décrit des liens de parenté précis entre deux
  personnes, sans limite de profondeur et sans s'arrêter aux frontières du
  foyer. Ces liens se saisissent dans l'admin Django ; chacun ajoute une
  génération que l'arbre affiche aussitôt.

Aucune migration n'est nécessaire : le schéma sait déjà dire « A est parent
de B ». Ce qui manquait, c'était de le lire.

L'arbre est schématique, et deux limites sont assumées : une génération
forme une seule rangée, donc des cousins s'alignent sur la même barre de
fratrie sans qu'un trait les rattache à leur parent respectif ; et la
parenté est lue en plusieurs requêtes, une par génération, donc une
modification faite dans l'admin pendant l'affichage peut se voir à moitié.
Les deux se corrigeraient en imbriquant les rangées et en matérialisant le
graphe d'un coup — au prix d'un tracé que la page n'a pas besoin de payer.
"""

from collections import defaultdict, namedtuple

from django.db.models import Q

from apps.core.models import FamilyRelationship

from .models import Member

# Garde-fou : une fiche famille reste une page, pas le graphe de l'assemblée.
MAX_TREE_MEMBERS = 120

# Le père à gauche, la mère à droite, puis les personnes sans genre renseigné.
_GENDER_ORDER = {"M": 0, "F": 1}

# Voyelles devant lesquelles « de » s'élide : « Grands-parents d'Esther ».
# Le h muet est laissé de côté à dessein : rien dans la fiche ne dit si un
# prénom prend « d'Hélène » ou « de Henri », et une élision fautive se lit
# plus mal qu'un « de » de trop.
_ELIDED_BEFORE = "aeiouàâäéèêëîïôöùûü"

# Les liens relevés, passés ensemble plutôt qu'un par un. `parent` ne retient
# que la parenté directe, seule à désigner un côté de la famille ; `ancestry`
# porte en plus l'écart de générations, qu'un lien de grand-parent fixe à deux.
_Links = namedtuple("_Links", "parent spouse ancestry")

_RELATION = FamilyRelationship.RelationType

# Décalage de génération que chaque lien impose à `from_member` par rapport à
# `to_member`. Les liens latéraux (fratrie, cousins, oncles) sont volontairement
# absents : ils élargiraient l'arbre à toute la parentèle au lieu de l'allonger.
_LEVEL_SHIFT = {
    _RELATION.PARENT: -1,
    _RELATION.CHILD: 1,
    _RELATION.GRANDPARENT: -2,
    _RELATION.GRANDCHILD: 2,
    _RELATION.SPOUSE: 0,
}

# Génération de départ de chaque rôle du foyer. OTHER n'en a pas : une personne
# dont on ignore la place ne doit pas être posée au hasard dans l'arbre.
_ROLE_LEVEL = {
    Member.FamilyRole.PARENT: -1,
    Member.FamilyRole.HEAD: 0,
    Member.FamilyRole.SPOUSE: 0,
    Member.FamilyRole.CHILD: 1,
}

_COUPLE_ROLES = (Member.FamilyRole.HEAD, Member.FamilyRole.SPOUSE)

# Combien de rangées un lien d'ascendance impose entre les deux personnes.
_ANCESTRY_GAP = {
    _RELATION.PARENT: 1,
    _RELATION.CHILD: 1,
    _RELATION.GRANDPARENT: 2,
    _RELATION.GRANDCHILD: 2,
}

# Liens qui se lisent du plus jeune vers le plus ancien.
_UPWARD = (_RELATION.CHILD, _RELATION.GRANDCHILD)

# Noms des générations, lus depuis celle des enfants du foyer (distance 0).
_LEVEL_NAMES = {
    -4: "Arrière-arrière-grands-parents",
    -3: "Arrière-grands-parents",
    -2: "Grands-parents",
    -1: "Parents",
    0: "Enfants",
    1: "Petits-enfants",
    2: "Arrière-petits-enfants",
}

_PERSON_NAMES = {
    -4: (
        "Arrière-arrière-grand-père",
        "Arrière-arrière-grand-mère",
        "Arrière-arrière-grand-parent",
    ),
    -3: ("Arrière-grand-père", "Arrière-grand-mère", "Arrière-grand-parent"),
    -2: ("Grand-père", "Grand-mère", "Grand-parent"),
    -1: ("Père", "Mère", "Parent"),
    0: ("Enfant", "Enfant", "Enfant"),
    1: ("Petit-fils", "Petite-fille", "Petit-enfant"),
    2: ("Arrière-petit-fils", "Arrière-petite-fille", "Arrière-petit-enfant"),
}


def level_label(distance, gendered=True):
    """Nom de la génération située à `distance` de celle des enfants.

    Sans descendance affichée, la rangée centrale est celle du couple et non
    celle des enfants : l'annoncer « Enfants » tromperait un lecteur d'écran,
    seul destinataire de ce titre.
    """
    if distance == 0 and not gendered:
        return "Foyer"
    if distance in _LEVEL_NAMES:
        return _LEVEL_NAMES[distance]
    if distance < 0:
        return f"Ascendants ({-distance} générations)"
    return f"Descendants ({distance} générations)"


def _person_label(member, distance, gendered):
    """Ce que la personne est dans l'arbre, écrit sous son nom.

    `family_role` dit le rôle administratif dans le foyer (« Chef de
    famille ») ; l'arbre, lui, se lit en « Père », « Grand-mère ». Les noms
    genrés n'ont de sens que par rapport à une génération d'enfants : sans
    elle, on garde le terme neutre, et sans genre renseigné aussi — plutôt que
    d'inventer un grand-père qui serait peut-être une grand-mère.
    """
    if distance == 0 and not gendered:
        return member.get_family_role_display() or "Membre du foyer"
    names = _PERSON_NAMES.get(distance)
    if names is None:
        side = "Ascendant" if distance < 0 else "Descendant"
        return f"{side} ({abs(distance)} générations)"
    male, female, neutral = names
    if not gendered:
        return neutral
    return {"M": male, "F": female}.get(member.gender) or neutral


def _of_name(first_name):
    """« de Jonas », mais « d'Esther »."""
    if first_name and first_name[0].lower() in _ELIDED_BEFORE:
        return f"d'{first_name}"
    return f"de {first_name}"


def _order_couple(members):
    """Ordonne une rangée : père à gauche, mère à droite."""
    return sorted(
        members,
        key=lambda m: (
            _GENDER_ORDER.get(m.gender, 2),
            0 if m.family_role == Member.FamilyRole.HEAD else 1,
            m.last_name,
            m.first_name,
        ),
    )


def _order_siblings(members):
    """La fratrie se lit de l'aîné au plus jeune ; sans date, par nom."""
    return sorted(
        members,
        key=lambda m: (
            m.date_of_birth is None,
            m.date_of_birth,
            m.last_name,
            m.first_name,
        ),
    )


def _seed_from_household(members):
    """Place les membres du foyer d'après leur rôle familial."""
    levels, known, others = {}, {}, []
    for member in members:
        known[member.pk] = member
        level = _ROLE_LEVEL.get(member.family_role)
        if level is None:
            others.append(member)
        else:
            levels[member.pk] = level

    # Sans chef de famille désigné, un foyer n'afficherait que des enfants
    # suspendus dans le vide : le premier membre non placé sert d'ancrage.
    if not any(level == 0 for level in levels.values()) and others:
        anchor = others.pop(0)
        levels[anchor.pk] = 0
    return levels, known, others


def _scan_wave(rows, levels, links):
    """Ce qu'une vague de liens apprend sur les générations."""
    discovered = {}
    for from_id, to_id, kind in rows:
        shift = _LEVEL_SHIFT[kind]
        gap = _ANCESTRY_GAP.get(kind)
        if gap is None:
            links.spouse.add((from_id, to_id))
        else:
            older, younger = (to_id, from_id) if kind in _UPWARD else (from_id, to_id)
            links.ancestry.add((older, younger, gap))
            if gap == 1:
                links.parent.add((older, younger))
        # Deux liens peuvent prétendre à des générations différentes pour la
        # même personne : on garde le premier dans un ordre stable, pour que
        # deux affichages de la page se ressemblent.
        if from_id in levels and to_id not in levels:
            discovered.setdefault(to_id, levels[from_id] - shift)
        elif to_id in levels and from_id not in levels:
            discovered.setdefault(from_id, levels[to_id] + shift)
    return discovered


def _expand_through_relationships(levels, known):
    """Remonte et descend la parenté, génération par génération.

    Chaque vague interroge les liens qui touchent les personnes découvertes à
    la vague précédente : l'arbre s'allonge tant qu'il y a des liens, et
    s'arrête de lui-même quand il n'y en a plus.
    """
    links = _Links(parent=set(), spouse=set(), ancestry=set())
    frontier = set(levels)
    while frontier and len(levels) < MAX_TREE_MEMBERS:
        rows = (
            FamilyRelationship.objects.filter(
                Q(from_member_id__in=frontier) | Q(to_member_id__in=frontier),
                relationship_type__in=list(_LEVEL_SHIFT),
            )
            .order_by("from_member_id", "to_member_id")
            .values_list("from_member_id", "to_member_id", "relationship_type")
        )

        discovered = _scan_wave(rows, levels, links)
        if not discovered:
            break
        # Le plafond vaut aussi à l'intérieur d'une vague : un membre très
        # relié ne doit pas la faire déborder d'un coup.
        budget = MAX_TREE_MEMBERS - len(levels)
        if len(discovered) > budget:
            discovered = dict(sorted(discovered.items())[:budget])
        levels.update(discovered)
        frontier = set(discovered)

    missing = set(levels) - set(known)
    if missing:
        known.update({m.pk: m for m in Member.objects.filter(pk__in=missing)})
    return links


def _reaches(start, target, children):
    """Dit si `target` descend de `start` dans les liens relevés."""
    seen, stack = set(), [start]
    while stack:
        node = stack.pop()
        if node == target:
            return True
        if node in seen:
            continue
        seen.add(node)
        stack.extend(children.get(node, ()))
    return False


def _lift_above_descendants(levels, acyclic):
    """Remonte chaque ascendant au-dessus de toute sa descendance.

    Le parcours est itératif à dessein : une lignée profonde ne doit pas
    épuiser la pile de Python et rendre un 500 sur la fiche famille, et rien
    ne borne le nombre de membres qu'un foyer peut compter.
    """
    settled = {}
    for start in sorted(levels):
        stack = [(start, False)]
        while stack:
            member_id, ready = stack.pop()
            if member_id in settled:
                continue
            if not ready:
                stack.append((member_id, True))
                stack.extend(
                    (younger_id, False)
                    for younger_id, _ in acyclic.get(member_id, ())
                    if younger_id not in settled
                )
                continue
            level = levels[member_id]
            for younger_id, gap in acyclic.get(member_id, ()):
                level = min(level, settled[younger_id] - gap)
            settled[member_id] = level
    levels.update(settled)


def _settle_generations(levels, links):
    """Un lien de parenté explicite a le dernier mot sur le rôle du foyer.

    `Member.family_role` n'offre que PARENT, HEAD, SPOUSE, CHILD et OTHER :
    qui rattache un arrière-grand-parent au foyer n'a pas d'autre choix que
    « Parent », et toute l'ascendance s'écraserait alors sur une seule
    rangée. Le rôle n'est donc qu'une amorce. Un lien `PARENT`, lui, dit que
    l'ascendant est au moins une rangée au-dessus de son enfant, et les
    conjoints rejoignent la plus haute de leurs deux rangées — sans quoi
    corriger le père laisserait la mère une génération plus bas.

    Les corrections ne font que remonter : la boucle décroît donc toujours et
    s'arrête d'elle-même. Le plafond d'itérations n'est qu'un garde-fou.
    """
    ancestry = defaultdict(list)
    for older_id, younger_id, gap in sorted(links.ancestry):
        if older_id != younger_id and older_id in levels and younger_id in levels:
            ancestry[older_id].append((younger_id, gap))
    descendants = {
        older_id: [younger_id for younger_id, _ in kids]
        for older_id, kids in ancestry.items()
    }

    # Une ascendance qui boucle ne décrit aucune génération : on écarte les
    # liens du cycle plutôt que d'empiler des ascendants imaginaires.
    acyclic = {
        older_id: [
            (younger_id, gap)
            for younger_id, gap in kids
            if not _reaches(younger_id, older_id, descendants)
        ]
        for older_id, kids in ancestry.items()
    }

    # Deux personnes que l'ascendance sépare ne peuvent pas être mariées sur
    # la même rangée : la contrainte de conjoint contredirait celle de
    # parenté, et les deux se feraient descendre l'une l'autre sans fin. La
    # parenté, plus précise, garde la main ; le lien de conjoint est écarté.
    couples = [
        (one_id, other_id)
        for one_id, other_id in sorted(links.spouse)
        if one_id in levels
        and other_id in levels
        and not _reaches(one_id, other_id, descendants)
        and not _reaches(other_id, one_id, descendants)
    ]

    for _ in range(len(levels) + 1):
        before = dict(levels)
        _lift_above_descendants(levels, acyclic)
        for first, second in couples:
            highest = min(levels[first], levels[second])
            levels[first] = levels[second] = highest
        if levels == before:
            break


def _group(key, members, caption=""):
    """Un groupe d'une rangée.

    Le trait de couple ne se dessine qu'entre deux personnes : à trois ou
    plus, la rangée réunirait des gens dont rien ne dit qu'ils sont mariés.
    """
    return {
        "key": key,
        "caption": caption,
        "members": members,
        "bonded": len(members) == 2,
    }


def _parent_anchors(members, below, parent_links):
    """L'enfant de la rangée du dessous auquel chaque ascendant se rattache."""
    anchors = {}
    for member in members:
        for child in below:
            if (member.pk, child.pk) in parent_links:
                anchors[member.pk] = child.pk
                break
    return anchors


def _are_spouses(one, other, spouse_links):
    return (one.pk, other.pk) in spouse_links or (other.pk, one.pk) in spouse_links


def _inherit_spouse_anchors(members, anchors, spouse_links):
    """Un conjoint dont la parenté n'est pas saisie suit le côté de l'autre.

    Sans cela le couple d'ascendants est coupé en deux : l'un à son côté,
    l'autre dans un « Côté non précisé » posé juste à côté de lui.

    Deux conjoints rattachés à des côtés différents ne tranchent rien : la
    personne reste alors sans côté, plutôt que d'en recevoir un au hasard du
    premier rencontré. Le côté hérité ne se propage pas non plus de conjoint
    en conjoint : il vient toujours d'une parenté réellement saisie.
    """
    inherited = {}
    for member in members:
        if member.pk in anchors:
            continue
        sides = {
            anchors[other.pk]
            for other in members
            if other.pk in anchors and _are_spouses(member, other, spouse_links)
        }
        if len(sides) == 1:
            inherited[member.pk] = sides.pop()
    anchors.update(inherited)


def _ascendant_groups(members, below, links, label):
    """Groupe des ascendants par côté : chacun au-dessus de son enfant."""
    anchors = _parent_anchors(members, below, links.parent)
    _inherit_spouse_anchors(members, anchors, links.spouse)

    if not anchors:
        # Aucun lien saisi : un seul groupe, ce qui reste exact — on n'affiche
        # pas un côté de la famille qu'on ignore.
        return [_group("tous", _order_couple(members))]

    groups = []
    for child in below:
        branch = [m for m in members if anchors.get(m.pk) == child.pk]
        if branch:
            groups.append(
                _group(
                    f"cote-{child.pk}",
                    _order_couple(branch),
                    caption=f"{label} {_of_name(child.first_name)}",
                )
            )
    unknown = [m for m in members if m.pk not in anchors]
    if unknown:
        groups.append(
            _group("cote-inconnu", _order_couple(unknown), caption="Côté non précisé")
        )
    return groups


def _build_level(level, by_level, order, links, gendered):
    """Compose une rangée de l'arbre : son nom et ses groupes."""
    distance = level - (1 if gendered else 0)
    label = level_label(distance, gendered)
    members = by_level[level]
    for member in members:
        member.tree_label = _person_label(member, distance, gendered)

    if level < 0:
        below = next((by_level[n] for n in order if n > level), [])
        groups = _ascendant_groups(members, below, links, label)
    elif level == 0:
        # Le couple du foyer forme un groupe ; une personne arrivée par un
        # lien de parenté (le frère du chef de famille, par exemple) se tient
        # à côté, sans trait de couple qui la marierait au passage.
        couple = [m for m in members if m.family_role in _COUPLE_ROLES]
        apart = [m for m in members if m.family_role not in _COUPLE_ROLES]
        groups = [_group("foyer", couple)] if couple else []
        groups += [_group(f"a{m.pk}", [m]) for m in apart]
    else:
        # Une fratrie n'est pas un couple : chaque personne porte sa branche.
        groups = [_group(f"p{m.pk}", [m]) for m in members]

    return {"key": f"gen{level}", "label": label, "groups": groups}


def build_family_tree(members):
    """Range les membres par génération, de la plus ancienne à la plus jeune.

    Les rangées vides n'existent pas : un foyer sans grands-parents connus
    commence aux parents, sans trou ni trait pendant.
    """
    levels, known, others = _seed_from_household(members)
    links = _expand_through_relationships(levels, known)
    _settle_generations(levels, links)

    by_level = defaultdict(list)
    for member_id, level in levels.items():
        member = known.get(member_id)
        if member is not None:
            by_level[level].append(member)

    order = sorted(by_level)
    # Chaque rangée est ordonnée une fois pour toutes : les groupes d'une
    # génération suivent l'ordre de celle du dessous, sans quoi les
    # grands-parents maternels se retrouvent au-dessus du père.
    for level in order:
        by_level[level] = (
            _order_couple(by_level[level])
            if level <= 0
            else _order_siblings(by_level[level])
        )

    # Les noms genrés (« Père », « Grand-mère ») se lisent depuis la
    # génération des enfants : sans descendance affichée, ils n'ont pas de
    # point de référence.
    gendered = any(level >= 1 for level in order)

    # Un membre du foyer sans rôle peut être rattrapé par un lien de
    # parenté : il prend sa place dans une génération, et ne doit plus
    # figurer aussi parmi les autres membres.
    others = [m for m in others if m.pk not in levels]
    for member in others:
        member.tree_label = member.get_family_role_display() or "Membre du foyer"

    return {
        "levels": [
            _build_level(level, by_level, order, links, gendered) for level in order
        ],
        "couple": by_level.get(0, []),
        "children": by_level.get(1, []),
        "others": others,
        "has_any": bool(order or others),
    }

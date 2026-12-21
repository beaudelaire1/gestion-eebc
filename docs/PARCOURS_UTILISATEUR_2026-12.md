# Parcours utilisateur complet — décembre 2026

Parcours de l'application web Gestion EEBC, mené en local sur `main` (`1310bf1`),
le 20 décembre 2026.

## Conditions

- Serveur local `runserver` sur `http://127.0.0.1:8077`, réglages `gestion_eebc.settings.dev`.
- Base SQLite locale de test (`db.sqlite3`), **pas la production**. Une copie de la base
  d'avant parcours est gardée hors du dépôt.
- Services externes coupés pour le parcours : e-mails vers la console, Stripe, WhatsApp,
  Sentry et Cloudinary désactivés (voir constat P-01).
- Navigateur : Chrome de l'utilisateur, session administrateur ouverte par lui.
- Les données créées pendant le parcours portent toutes le mot « PARCOURS » ou « parcours ».
  Dans la base locale : membre Test PARCOURS, enfant Lina PARCOURS, jeune Noa PARCOURS,
  dîme TRX-202612-8912 de 50 €, événement « Culte test parcours », demande de transport n° 3,
  équipement « PARCOURS name » (supprimé), article « Brouillon PARCOURS », planning
  janvier 2027 Macouria, budget « Budget PARCOURS », utilisateur `pa_parcours`.

## Légende

| Gravité | Sens |
|---|---|
| **Bloquant** | Une tâche courante est impossible, ou des données sont exposées ou envoyées à tort. |
| **Majeur** | La tâche aboutit mal, ou l'utilisateur est induit en erreur. |
| **Mineur** | Gêne, incohérence ou finition. |

Chaque constat indique où il se voit, comment le reproduire, ce qui se passe et ce qui
était attendu.

---

## Synthèse

**Bloquant — à corriger avant que les équipes ne s'en servent** — *corrigé sur la branche
`fix/parcours-bloquants` (voir « Corrections » en fin de document)*

1. Aucun reçu PDF ne sort, ni pour une transaction ni pour un don de campagne (P-03, P-03 bis).
2. Un trésorier ne peut ni valider une transaction, ni soumettre un budget, ni envoyer un reçu
   fiscal, ni lancer l'OCR (P-02).
3. Six pages plantent : exports chauffeurs et inventaire, catégories d'inventaire, suppression
   d'une catégorie de budget ou d'une annonce sans auteur (P-09).
4. Le tableau de bord des groupes plante pour le responsable de groupe (P-10).
5. La notification d'un événement à tous les membres n'atteint personne, sans le dire (P-03).
6. En local, l'application parle aux vrais services : e-mails, Stripe live, WhatsApp (P-01).
7. Modifier un utilisateur lui retire ses rôles chauffeur, moniteur ou responsable de club (P-18).

**Majeur — confidentialité, conformité, confiance dans l'outil**

8. Chauffeurs, moniteurs, diacres… voient la trésorerie et tout le menu (P-11).
9. Envoi des notifications du planning, publication, remplacement d'un déroulé de culte :
   déclenchés par un simple lien, sans confirmation ni protection CSRF (P-12).
10. Pas de mentions légales ni de politique de confidentialité sur le site public (P-15).
11. Mot de passe en clair dans l'e-mail d'invitation (P-19) ; « e-mail envoyé » affiché
    alors que personne n'a été prévenu d'un transport (P-20).
12. Erreurs de formulaire invisibles (P-04), chiffres du tableau de bord faux (P-05),
    identifiant de site erroné (P-06), superutilisateur bloqué sur les événements (P-13).

**Ce qui tient bien :** création de demandes de transport, d'équipements, de plannings de
cultes, de budgets et d'articles ; contrôle d'accès des pages (aucune fuite par l'adresse), consentement
santé des mineurs, dépôt de fichiers, anti-spam du site public, envoi de messages ciblé,
affichage téléphone du site public.

## Constats

### P-01 — Bloquant — Le serveur local utilise les services de production

- **Où :** `gestion_eebc/settings/base.py:13` charge `.env` ; `gestion_eebc/settings/dev.py:49-51`.
- **Reproduire :** lancer `runserver --settings=gestion_eebc.settings.dev` avec le `.env` du poste.
- **Constat :** les réglages effectifs en local sont l'envoi d'e-mails Hostinger réel
  (`EMAIL_BACKEND=hostinger` n'est pas neutralisé par `dev.py`), une clé Stripe **live**,
  le jeton WhatsApp, le DSN Sentry de production et l'URL Cloudinary.
- **Risque :** un test d'envoi de message, de reçu ou de don depuis la base locale, qui
  contient des adresses réelles, part vraiment ; les erreurs locales polluent Sentry.
- **Attendu :** en développement, e-mails vers la console et clés Stripe de test
  uniquement, quel que soit le contenu de `.env`.
- **Mesure prise pour le parcours :** `.claude/launch.json` force ces variables à vide ou
  à `console`. Aucun e-mail n'a été journalisé avant cette mesure (vérifié dans `EmailLog`).

### P-02 — Bloquant — Quatre boutons des finances ouvrent une page d'erreur 405

- **Reproduire :** Finances → une transaction « En attente » → **Valider**.
- **Constat :** page blanche, `Method Not Allowed (GET)`. La transaction reste en attente.
  C'est le seul endroit de l'interface qui permet de valider une transaction.
- **Cause :** les vues ont été restreintes à `POST` (`apps/finance/security_views.py`)
  mais les gabarits ont gardé un lien `<a href>`. Recherche faite sur tous les gabarits :

| Bouton | Gabarit | Vue |
|---|---|---|
| Valider (transaction) | `templates/finance/transaction_detail.html:16` | `finance:transaction_validate` |
| Soumettre (budget) | `templates/finance/budget/detail.html:56` | `finance:budget_submit` |
| Lancer OCR (justificatif) | `templates/finance/receipt_proof_list.html:175` | `finance:receipt_process_ocr` |
| Envoyer par e-mail (reçu fiscal) | `templates/finance/tax_receipt_detail.html:13` | `finance:tax_receipt_send` |

- **Attendu :** un petit formulaire `POST` avec jeton CSRF à la place de chaque lien.
- **Remarque :** le bouton Valider est affiché selon `perms.finance.change_financialtransaction`
  (permissions Django) et non selon le rôle `finance` du système de rôles maison : un
  utilisateur au seul rôle `finance` risque de ne jamais le voir.

### P-03 — Bloquant — `Member.get_full_name()` n'existe pas : reçus et notifications cassés

- **Reproduire :** créer une transaction liée à un membre → **Reçu PDF**.
- **Constat :** erreur 500, `AttributeError: 'Member' object has no attribute 'get_full_name'`.
  Le modèle `Member` expose `full_name`, pas `get_full_name()`.
- **Endroits touchés (recherche sur tout le code) :**

| Endroit | Effet |
|---|---|
| `apps/finance/pdf_service.py:678` | Reçu PDF d'une transaction liée à un membre : erreur 500 (reproduit). |
| `apps/finance/pdf_service.py:569` | Reçu d'un don en ligne fait par un membre : erreur. |
| `apps/finance/views.py:300` (`member_info_api`) | Pré-remplissage d'un reçu depuis un membre (`templates/campaigns/donation_form.html:172`) : erreur 500. |
| `apps/communication/services.py:471-481` | Notification d'événement « à tous les membres » : filtre sur `Member.is_active`, champ inexistant, puis `get_full_name()`. L'exception est avalée (`logger.warning`) : **aucun destinataire, sans erreur visible**. |

### P-03 bis — Bloquant — Aucun reçu PDF de transaction ni de don de campagne ne fonctionne

- **Constat (script sur 391 pages) :** les reçus des transactions 113, 114, 115, sans
  membre lié, et des dons de campagne 2, 3, 4 échouent aussi :
  `UndefinedError: 'operator_code' is undefined`.
- **Cause :** les gabarits PDF Jinja utilisent `StrictUndefined`
  (`apps/finance/pdf_service.py:544`). `donation_receipt.html.j2:113` lit `operator_code`,
  que `generate_transaction_receipt_pdf` ne met pas dans son contexte. Seul le reçu de don
  en ligne le fournit (`pdf_service.py:626`).
- **Effet combiné avec P-03 :** avec un membre lié, l'erreur vient de `get_full_name()` ;
  sans membre, de `operator_code`. **Le bouton « Reçu PDF » échoue dans tous les cas.**

### P-09 — Bloquant — Six autres pages plantent (erreur 500) en administrateur

| Page | Erreur | Cause |
|---|---|---|
| Exports → chauffeurs (Excel et PDF), `/app/exports/transport/chauffeurs/…` | `FieldError: is_active` | `apps/core/export_views.py:1010,1026,1046,1053` filtrent sur `is_active`, alors que `DriverProfile` a `is_available`. |
| Exports → inventaire (Excel et PDF), `/app/exports/inventaire/…` | `ImportError: Item` | `export_views.py:1072,1112` importent `Item`, alors que le modèle s'appelle `Equipment`. |
| Inventaire → Catégories, `/app/inventory/categories/` | `AttributeError: equipment_set` | `apps/inventory/views.py:214-215,321,330,340` : la relation s'appelle `equipment` (`related_name`). La suppression de catégorie est touchée aussi. |
| Suppression d'une annonce sans auteur, `/app/communication/announcements/<id>/delete/` | `VariableDoesNotExist` | Le gabarit lit `announcement.created_by.username` en argument de filtre alors que `created_by` est vide. |
| Suppression d'une catégorie de budget, `/app/finance/budget-categories/<id>/delete/` | `VariableDoesNotExist` | `budget_category_delete_confirm.html` utilise `budget_requests_count`, que la vue ne fournit pas. |

### P-10 — Bloquant — Le tableau de bord des groupes plante pour un responsable de groupe

- **Reproduire :** se connecter avec le seul rôle `responsable_groupe` → Groupes → Tableau de bord
  (`/app/groups/dashboard/`).
- **Constat :** erreur 500, `ValueError: Cannot query "…": Must be "Member" instance`.
- **Cause :** `apps/groups/views.py:285` filtre `groups.filter(leader=request.user)`, alors
  que `Group.leader` pointe vers `members.Member`, pas vers le compte utilisateur. Il faut
  passer par la fiche membre liée au compte.
- C'est précisément le rôle à qui cette page est destinée ; l'administrateur, lui, n'est
  pas touché.

### P-18 — Bloquant — Modifier un utilisateur lui retire les rôles chauffeur, moniteur ou responsable de club

- **Reproduire :** Administration → Utilisateurs → un compte → Modifier.
- **Constat :** le formulaire ne propose que 8 rôles sur 12 : `chauffeur`, `moniteur`,
  `responsable_club` et `membre` n'ont pas de case
  (`apps/accounts/views.py:392`, liste `role_choices` écrite en dur).
- **Effet :** l'enregistrement remplace tous les rôles par les cases cochées
  (`apps/accounts/views.py:384`, `user.role = ','.join(roles)`). Corriger le téléphone d'un
  moniteur ou d'un chauffeur lui retire donc son rôle, et son accès au club biblique ou au
  transport, sans avertissement.
- **Autre conséquence :** on ne peut pas faire d'un utilisateur un chauffeur ou un moniteur
  depuis cet écran.
- **Attendu :** la liste vient de `User.Role.choices`, et les rôles que l'auteur n'a pas le
  droit d'attribuer sont conservés tels quels.

### P-19 — Majeur — L'e-mail d'invitation contient le mot de passe en clair

- **Reproduire :** Administration → Utilisateurs → Créer (vérifié avec l'e-mail capté en local).
- **Constat :** le message contient à la fois le lien d'activation **et** le mot de passe
  temporaire en clair, alors que le texte dit que la personne choisira son mot de passe à
  l'activation. Toute personne qui lit la boîte de réception, ou un transfert du message,
  a l'accès.
- **Attendu :** le lien d'activation seul, à durée limitée.
- La version texte du message colle deux mots : « Baptistede Cabassou ».

### P-20 — Majeur — « E-mail de confirmation envoyé » alors que personne n'a été prévenu

- **Reproduire :** créer une demande de transport sans e-mail → Assigner un chauffeur →
  statut Confirmé.
- **Constat :** le message dit « Chauffeur assigné et email de confirmation envoyé à
  Test PARCOURS » ; le journal du serveur dit « Pas d'email pour la demande 3 ».
- **Cause :** `apps/transport/views.py:741-744` affiche le succès sans regarder si
  `send_confirmation_email` a envoyé quoi que ce soit.
- **Effet :** le coordinateur croit la personne prévenue ; elle ne sait pas qu'un chauffeur
  vient la chercher. Il faut dire « pas d'e-mail : prévenir par téléphone au 0694… ».

### P-21 — Mineur — Inventaire : restauration promise mais absente, historique faux

- La confirmation de suppression annonce que l'équipement « pourra être restauré si
  nécessaire » (`templates/inventory/equipment_delete_confirm.html:20`) ; aucune page ni
  route ne permet de le restaurer. Règle du dépôt : ne pas annoncer une fonction non branchée.
- L'historique d'une modification de quantité de 1 à 3 affiche « Quantity: 3 → 3 » :
  ancienne valeur fausse et nom du champ en anglais.

### P-11 — Majeur — Trésorerie et menus complets affichés à tous les rôles de service

- **Reproduire :** se connecter avec un seul rôle parmi chauffeur, moniteur, diacre, ancien,
  encadrant, responsable de club ou de groupe → tableau de bord.
- **Constat (vérifié pour les 10 rôles autres que membre et admin) :**
  - bloc **Trésorerie** avec entrées, sorties et solde du mois ;
  - **campagnes** avec montants collectés et objectifs ;
  - présences du club biblique, effectifs membres et enfants ;
  - menu latéral complet : Finances, Gestion, Jeunesse, Club Biblique, Site Web (CMS),
    Administration. Un clic sur ces entrées renvoie vers l'accueil (302), sans message utile.
- **Cause :** `apps/dashboard/views.py` ne distingue que le « membre ordinaire »
  (`is_ordinary_member`) ; `templates/base.html:173` affiche tout le menu dès que
  `has_management_role` est vrai, sans regarder quel rôle.
- **Attendu :** chaque bloc et chaque section de menu n'apparaît qu'aux rôles qui y ont
  accès ; un chauffeur ne voit pas les finances de l'église.
- **Même famille :**
  - un **membre** voit sur une fiche de groupe les boutons « Modifier », « Gérer les membres »,
    « Planifier réunion », « Générer réunions », qui lui sont refusés ;
  - le **Centre d'export** s'ouvre pour un chauffeur et annonce « 11 accès disponibles »,
    « Import finance Excel », « Template membres », tous refusés ensuite ;
  - le menu utilisateur de **tous** les rôles, membre compris, propose « Administration ».

### P-12 — Majeur — Des actions modifient des données à la simple ouverture d'un lien

Les vues suivantes acceptent une requête `GET` et agissent aussitôt, sans formulaire ni
jeton CSRF. Un lien ouvert par erreur, un préchargement du navigateur ou une image piégée
dans un e-mail suffit à les déclencher pour un utilisateur connecté.

| Action | Vue | Effet |
|---|---|---|
| Envoyer les notifications du planning | `apps/worship/views.py:489` `send_notifications` | Notifie tous les serviteurs de tous les cultes du mois. |
| Publier le planning | `apps/worship/views.py:479` `publish_schedule` | Publie le planning. |
| Générer les dimanches | `apps/worship/views.py:457` `generate_sundays` | Crée des cultes. |
| Appliquer un modèle de culte | `apps/worship/views.py:297` `apply_template` | **Supprime** le déroulé existant du culte, puis le remplace. |
| Activer / désactiver une annonce | `apps/communication/views.py:485` | Change la visibilité. |
| Tout marquer comme lu | `apps/communication/views.py:342` | Marque toutes les notifications lues (vérifié par le script). |

Les trois premières sont des liens `<a>` dans `templates/worship/schedule_detail.html:10,16,22`.

### P-13 — Majeur — Un superutilisateur sans rôle `admin` ne peut pas modifier ni annuler un événement

- **Constat :** le compte `admin` de la base locale, superutilisateur avec le rôle
  `membre`, est renvoyé de `/app/events/<id>/edit/` et `/cancel/` avec « Vous ne pouvez
  modifier que les événements que vous organisez ».
- **Cause :** `apps/events/views.py:616,653` testent `has_role('admin')` au lieu de la
  propriété `User.is_admin`, qui inclut le superutilisateur. 18 tests `has_role('admin')`
  du même genre existent dans `apps/`.
- **À vérifier en production :** le rôle enregistré pour `pi_laurole` et `be_vilme`.

### P-04 — Majeur — Les messages d'erreur de formulaire sont invisibles ou absents

- **Reproduire (enfant) :** Club biblique → Enfants → Ajouter → remplir une allergie sans
  cocher l'accord du responsable légal → Créer.
- **Constat :** la page se recharge en haut, sans bandeau. Le message existe, mais plus bas,
  en classe `text-danger` rendue **en blanc** (`rgb(255,255,255)`) en thème sombre, comme le
  texte d'aide ; la case n'est pas marquée invalide. L'utilisateur croit que le bouton ne
  fait rien.
- **Reproduire (transaction) :** envoyer une transaction que le serveur refuse (montant
  négatif contourné côté navigateur).
- **Constat :** le formulaire se réaffiche sans aucun message :
  `templates/finance/transaction_form.html` n'affiche pas `form.errors`.
- **Attendu :** bandeau « Le formulaire contient des erreurs » en haut, champ en rouge,
  défilement vers la première erreur.

### P-05 — Majeur — Chiffres du tableau de bord incohérents

| Indicateur | Affiché | Réalité constatée |
|---|---|---|
| Événements à venir (carte) | 0 | Le bloc juste en dessous liste l'événement du 27/12 ; l'accueil dit « 1 événement à venir ». |
| Membres église | 8 (« Actifs : 27 ») | 28 membres dans la liste, 27 actifs. |
| Enfants inscrits | 3 | 11 enfants dans le club biblique. |
| Trésorerie | « Avril 2026 » | Nous sommes en décembre 2026. |
| Campagnes actives | 3 campagnes, dont une « critique » | Leurs dates de fin (15/01, 01/03, 20/05/2026) sont passées. |

- Les montants des campagnes (990 €, 3 884 €, 13 100 €) n'apparaissent pas dans la
  trésorerie, où les fonds dédiés valent 0 €. À vérifier : soit ces dons ne sont pas
  comptabilisés, soit l'écran ne les agrège pas.

### P-06 — Majeur — Un membre sans site reçoit un identifiant « CAB »

- **Reproduire :** Membres → Ajouter → laisser « Site » vide → Créer.
- **Constat :** identifiant `EEBC-CAB-6909`, alors que la notification indique « Site : Non assigné ».
- **Attendu :** site obligatoire, ou identifiant neutre tant que le site n'est pas choisi.

### P-07 — Mineur — Accessibilité des formulaires

- Formulaire de transaction : aucun champ n'a d'étiquette liée (`label for`).
- Formulaire membre : date de naissance, genre, statut matrimonial, famille, site, statut,
  dates de baptême et de mariage sans étiquette liée.
- Liste des membres et des enfants : boutons d'affichage grille/liste sans nom accessible.

### P-15 — Majeur — Le site public n'a ni mentions légales ni politique de confidentialité

- **Constat :** aucun lien dans le pied de page (seulement « Nous contacter » et le
  crédit du studio) ; aucune route ni page CMS de ce type (`core_pagecontent` est vide,
  aucune URL `mentions`, `confidentialite`, `privacy`).
- **Pourquoi c'est important :** le site recueille des données personnelles par deux
  formulaires (contact, inscription) et, côté application, des données de santé de
  mineurs. Les mentions légales (éditeur, hébergeur) et l'information des personnes
  (RGPD : finalités, durée de conservation, droits, contact) sont obligatoires.
- **Attendu :** deux pages reliées depuis le pied de page et depuis chaque formulaire.

### P-16 — Mineur — Un événement interne apparaît sur le site public par défaut

- **Constat :** l'événement de test, créé depuis l'application sans toucher à la
  visibilité, est publié aussitôt sur `/evenements/` (badge « Public »).
- **À trancher :** si c'est voulu, le formulaire devrait le dire près du bouton ;
  sinon, la visibilité par défaut devrait être « membres ».

### P-17 — Mineur — Le message « session expirée » s'affiche au mauvais endroit

- **Reproduire :** laisser l'application inactive 30 minutes, puis ouvrir une page.
- **Constat :** l'écran de connexion n'affiche pas pourquoi on est déconnecté ; le
  message « Votre session a expiré en raison d'inactivité » apparaît plus tard, en haut
  de la page d'accueil du site public.

### P-14 — Mineur — Formulaires lus à la main, sans validation côté serveur

Un envoi vide (script, 67 formulaires de création et de modification testés) fait planter
quatre formulaires. Le navigateur bloque normalement l'envoi grâce à l'attribut `required`,
donc l'utilisateur ordinaire ne le voit pas ; un champ rempli d'espaces, lui, passe.

| Formulaire | Erreur | Endroit |
|---|---|---|
| Nouveau planning de cultes | `TypeError` (500) | `apps/worship/views.py:369`, `int(request.POST.get('year'))` |
| Nouveau budget | `TypeError` (500) | `apps/finance/budget_views.py:147`, même motif |
| Nouvelle famille, modifier une famille | `IntegrityError` (500) | `apps/members/family_views.py:159`, `Family.objects.create(name=None…)` |
| Nouveau reçu fiscal sans membre | 404 au lieu d'un message | `apps/finance/views.py:577`, `get_object_or_404(Member, pk=None)` |

Les 61 autres formulaires refusent proprement l'envoi vide. Attention : la détection
automatique des messages est grossière ; P-04 montre qu'un refus peut rester invisible.

### P-08 — Mineur — Finitions

- Téléphone suggéré au format de métropole (`+33 1 23 45 67 89`) au lieu de `0694 …`.
- Formulaire d'événement : « Titre * * » (deux astérisques).
- Fiche enfant : ni l'auteur ni la date de l'accord santé ne sont affichés ; titre « Père »
  affiché vide.
- Fiche événement : grand cadre vide quand il n'y a pas de description.
- Jeunesse (thème clair) : les icônes des cartes de statistiques sont écrasées en petits
  rectangles de couleur.
- Formulaire jeune : « Prénom* * », « Nom* * », etc. (astérisque en double) ; les champs
  Site, Famille et Fiche membre liée n'ont pas d'étiquette liée.
- Jeunesse : aucun groupe n'existe, la liste « Groupe » ne propose que « — Aucun groupe — ».

---

## Ce qui a été vérifié et fonctionne

- Les 61 pages du menu latéral répondent 200 en administrateur, sans erreur serveur ni
  texte provisoire (« à implémenter », « bientôt »…).
- Membres : recherche instantanée, fiche, fiche PDF, page de modification, confirmation de
  suppression, création avec message de succès.
- Club biblique : l'accord du responsable légal est bien exigé pour les données de santé ;
  l'enfant est placé automatiquement dans la classe de son âge.
- Événements : date de fin antérieure au début refusée avec un message clair.
- Recherche globale : membres, événements, transactions et enfants.
- Le lien « Voir détails » du calendrier transport, signalé par l'analyse automatique, est
  rempli par JavaScript : faux positif.
- Droits d'accès (script, 391 pages × 12 rôles + anonyme, limiteur de débit coupé sur la copie) :
  - anonyme : toutes les pages renvoient vers la connexion ;
  - membre : 33 pages ouvertes, 352 refusées ; son accueil est l'espace membre, sans chiffres ;
  - les notifications d'un autre compte et les documents à visibilité restreinte répondent
    404 aux rôles non concernés ;
  - aucune page n'envoie d'e-mail à la simple ouverture ;
  - aucune erreur propre à un rôle, hormis P-10.
- Dépôt de documents : PDF valide accepté ; exécutable déguisé en PDF, page HTML, SVG avec
  script, `.exe` et fichier de 60 Mo refusés avec un message clair (limite 20 Mo).
- Rédaction d'un message : l'e-mail part du secrétariat vers le seul destinataire saisi,
  sans copie ni destinataire ajouté.
- Site public : les 9 pages reliées répondent 200 ; contact et inscription refusent l'envoi
  vide avec un bandeau clair et sont protégés par Cloudflare Turnstile ; la page de don
  explique proprement que le paiement en ligne n'est pas configuré (cas du local).
- Téléphone (375 px, navigateur intégré, Chrome ne descendant pas sous 1 296 px) : accueil,
  contact, événements, nos églises, connexion sans défilement horizontal.
- Sécurité : les pages refusent d'être affichées dans un cadre (`X-Frame-Options`).
- Jeunesse : l'inscription exige l'accord du responsable légal pour les données de santé
  (refus vérifié), puis réussit ; fiche, modification, fiche PDF et confirmation de
  désactivation répondent.

---

## Avancement du parcours

| Étape | État |
|---|---|
| Les 61 pages du menu, en administrateur | Fait |
| Parcours à la main dans Chrome : membres, enfant du club biblique, jeune, transaction, événement, recherche, notifications | Fait |
| Toutes les pages atteignables (391) ouvertes avec les 12 rôles et sans connexion | Fait, analysé (P-09 à P-11) |
| Actions qui modifient des données sur simple ouverture | Fait (P-12) |
| 67 formulaires de création et de modification envoyés vides | Fait (P-14) |
| Dépôt de documents (type, contenu, taille) et envoi d'un message | Fait, conforme |
| Site public : liens, formulaires, don, mentions légales | Fait (P-15, P-16) |
| Affichage téléphone du site public et de la connexion | Fait, conforme |
| Parcours à la main dans Chrome : transport (demande, assignation), inventaire (création, modification, suppression), CMS (article brouillon), cultes (planning, dimanches, équipe), utilisateurs (création, rôles), budget (création, soumission), reçus fiscaux | Fait (P-18 à P-21) |
| Affichage téléphone de l'application connectée | **Non fait** : Chrome ne descend pas sous 1 296 px et le navigateur intégré n'a pas de session ouverte |
| Imports Excel réels (fichier déposé), activités et présences jeunesse, visites pastorales, familles en détail | **Non fait** à la main ; pages et formulaires couverts par les scripts |

Les scripts du parcours ont tourné sur des copies de la base locale, avec e-mails captés en
mémoire et services externes coupés ; ils sont dans le dossier temporaire de la session,
hors du dépôt.

## Corrections des bloquants (branche `fix/parcours-bloquants`)

| Constat | Correction | Test |
|---|---|---|
| P-01 | `settings/dev.py` : e-mails toujours en console, sauf `DEV_ALLOW_REAL_EMAIL=1` ; clé Stripe live ignorée (avertissement) ; jetons WhatsApp et Twilio vidés, sauf `DEV_ALLOW_REAL_MESSAGING=1` | `apps/core/test_parcours_regressions.py` |
| P-02 | Valider, Soumettre, Lancer OCR, Envoyer par e-mail : formulaires POST avec jeton CSRF ; Valider réservé aux rôles admin et finance | idem |
| P-03 | Nom du membre par `full_name` ; destinataires d'un événement : comptes inscrits, sinon membres au statut actif | `apps/finance/test_receipt_pdf_regressions.py` |
| P-03 bis | `operator_code` passé aux reçus de transaction et de don de campagne | idem |
| P-09 | Exports chauffeurs (`is_available`, `user.phone`, `capacity`, `license_plate`) et inventaire (`Equipment`) ; catégories d'inventaire (`equipment`, `is_active`, état neuf ou bon) ; annonce sans auteur ; comptes de lignes et demandes sur la suppression d'une catégorie de budget. Le motif `x.get_full_name\|default:x.username`, qui plante quand `x` est vide, est remplacé par `{% firstof %}` dans 19 gabarits | `apps/core/test_parcours_regressions.py` |
| P-10 | Filtre `leader__user=request.user` ; un administrateur garde la vue complète | idem |
| P-18 | Cases de rôles tirées de `User.Role.choices` (limitées à ce que l'auteur peut attribuer), pré-cochées ; les rôles que l'auteur ne peut pas attribuer sont conservés | idem |

Changement de comportement à connaître : la notification d'un événement sans inscrit part
désormais à tous les membres actifs (c'était l'intention du code, elle n'aboutissait jamais).

Le formulaire de suppression d'une catégorie de budget proposait une réassignation qui n'était
pas branchée : il est retiré, la suppression reste logique et les lignes gardent leur catégorie.

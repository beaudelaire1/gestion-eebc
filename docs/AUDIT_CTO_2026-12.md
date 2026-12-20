# Audit CTO — Gestion EEBC

Date : 20 décembre 2026
Branche lue : `fix/arbre-generation-ecrasee`. Correctifs appliqués sur `fix/audit-cto-2026-12`, issue de `origin/develop` (branche suivie par Coolify) — voir § 9.
Méthode : lecture du code, des runbooks et de l'historique git, rendu réel du site public en local (`runserver`, settings `dev`).
Gravité : **Critique** (données, sécurité, bloquant), **Majeur** (fonction clé, expérience), **Polish** (crédibilité, finition).

---

## 0. Verdict

Le socle technique n'est pas mauvais : Django 5.2 LTS, image Docker reproductible, préflight `check --deploy`, firewall Cloudflare, webhook Stripe signé et idempotent, une vraie couche de contrôle d'accès web. Le problème est ailleurs, et le client a raison sur le fond.

1. **Rien n'empêche aujourd'hui une seconde perte de données.** La sauvegarde hors application est dans `develop` depuis le 7 décembre (`b84bb62`, `4e7b772` ; ma copie locale de `develop` était en retard et m'avait fait conclure à tort qu'elle n'était pas fusionnée). Mais en production, toutes les cases « sauvegarde » des runbooks sont encore décochées : aucune sauvegarde n'est prouvée.
2. **Le produit montre ses coutures.** Des boutons d'approbation budgétaire répondent « Fonctionnalité à implémenter ». Le mobile enregistre des jetons push que le serveur ne sait pas utiliser. 103 icônes Font Awesome s'affichent vides parce que la librairie n'est chargée nulle part.
3. **L'« effet IA » est réel et mesurable :** neuf illustrations bibliques générées par IA (~22 Mo de PNG) en page d'accueil, 12 feuilles CSS empilées (`luxe-design.css`, `eebc-refined.css`, `eebc-ux.css`…), 447 couleurs hexadécimales distinctes, 119 emojis dans 41 templates, et des traces d'outils IA jusque dans le code (`Requirements: 18.1, 18.2`, ×50).
4. **Il n'existe aucun filet qualité.** La CI est à l'arrêt (compte GitHub bloqué pour facturation), et les contrôles de style sont en `continue-on-error`. La couverture locale est de 27,8 %, et `main` a 489 commits de retard sur la production.

---

## 1. Constats Critiques

### C1 — Aucune sauvegarde de production prouvée

| Élément | Constat | Preuve |
|---|---|---|
| Sauvegarde Coolify | Toutes les cases « sauvegarde », « copie S3 » et « restauration testée » sont décochées | `PRODUCTION_CHECKLIST_COOLIFY.md:92-100`, `SUIVI_POST_MIGRATION.md` §1 |
| Solution prête | `deploy/backup_encrypt_upload.sh`, `deploy/restore_postgres_check.sh` et `docs/SAUVEGARDE_RESTAURATION.md` sont dans `origin/develop`, mais leur mise en place sur le VPS n'est pas faite ; ils ne couvraient ni les médias, ni une seconde copie hors site, ni l'immuabilité, ni la supervision | `origin/develop` : `b84bb62`, `4e7b772` |
| Sauvegarde applicative | `backup_db` appelle `pg_dump`, absent de l'image : le `Dockerfile` n'installe pas `postgresql-client`. **Échec garanti** (la commande est désormais marquée comme non-production dans `develop`) | `Dockerfile:15-22`, `apps/core/management/commands/backup_db.py` |
| Emplacement | `BASE_DIR/backups`, dans la couche inscriptible du conteneur ; aucun volume n'est déclaré. Un redéploiement efface tout | `docker-compose.coolify.yml` (pas de `volumes:`), `backup_db.py:30` |
| Planification | Ces tâches dépendent de Celery Beat, volontairement non lancé : elles ne s'exécutent donc jamais | `gestion_eebc/celery.py:98`, `AGENTS.md` |
| Script historique | `backup_database.sh` vise Render, un hébergeur abandonné | `backup_database.sh:41` |
| Médias | Cloudinary est l'unique copie des photos, documents et fiches signées. Aucune exportation | `settings/prod.py:204-237` |
| Secrets | Aucun séquestre de `SECRET_KEY`, des clés Stripe et des mots de passe SMTP. Une restauration de base sans eux reste incomplète | — |

**Impact :** le même incident peut se reproduire demain, et cette fois on ne pourra plus plaider la surprise. Pire, le modèle `DatabaseBackup` et son admin donnent l'illusion qu'une sauvegarde existe.

**Correction :** voir § 8, architecture cible, désormais outillée (§ 9). Reste la mise en place sur le VPS.

### C2 — Fichiers `.dump` en clair sur le VPS

`/root/render_eebc.dump` et `/root/coolify_avant_restore.dump` contiennent, en clair, les données personnelles de 205 personnes, dont des mineurs (`SUIVI_POST_MIGRATION.md` §1). Ces fichiers ne figurent pas dans un stockage chiffré et ne sont soumis à aucune rétention. **Correction :** les chiffrer (`age`) dans le coffre de sauvegarde, puis les supprimer avec `shred`.

### C3 — API dons : modification, suppression et lecture croisée

Constat établi par lecture du code ; non reproduit par un test, à faire en premier.

- `DonationViewSet` est un `ModelViewSet` complet, sans `http_method_names`, et son sérialiseur rend `amount` et `status` modifiables. N'importe quel compte peut donc faire `PATCH /api/v1/donations/<id>/ {"status":"completed","amount":…}` ou `DELETE` sur ses propres dons en ligne (`apps/api/views.py:428`, `apps/api/serializers.py:415-427`).
- Le queryset filtre sur `donor_email = request.user.email`. Or `PUT /api/v1/profile/` laisse changer librement l'email (non vérifié, non unique sur `AbstractUser`) : il suffit de saisir celui d'un autre donateur pour lister ses dons (`apps/api/views.py:548-562`).

**Correction :** passer à `ReadOnlyModelViewSet` avec une action `create` explicite, filtrer sur `member__user` uniquement, rendre `email` lecture seule dans `ProfileSerializer` (changement d'email par lien de vérification), et ajouter les tests associés.

### C4 — Données de santé de mineurs sans cadre RGPD

`allergies` et `medical_notes` sont stockés pour les enfants du club biblique et les jeunes (`apps/bibleclub/models.py:191-192`, `apps/young/models.py:128-129`). Ce sont des données de santé, catégorie particulière au sens de l'article 9 du RGPD. Aucun code de consentement, de durée de conservation, d'anonymisation ou de purge n'existe dans `apps/` (recherche `consent|rgpd|retention|anonymi|purge` : zéro résultat hors migrations).

Par ailleurs, **la perte de données subie est une violation de données personnelles** (atteinte à la disponibilité, RGPD art. 4.12). Elle doit au minimum figurer au registre interne des violations (art. 33.5). Une notification à la CNIL sous 72 h s'impose si l'incident présente un risque pour les personnes : à qualifier avec le responsable de traitement, c'est-à-dire l'église.

### C5 — Aucun contrôle automatique avant production

- La CI GitHub échoue en quelques secondes : *account is locked due to a billing issue* (`SUIVI_POST_MIGRATION.md` §4).
- Même rétablie, `flake8`, `black` et `isort` sont en `continue-on-error`, et `pip-audit` en `|| true` (`.github/workflows/tests.yml:58-68`, `code-quality.yml:81`).
- Coolify déploie `develop` ; `main` a 489 commits de retard. La branche « principale » ne représente rien.

**Correction :** régler la facturation ou migrer la CI ; ne déployer que depuis une branche protégée, avec CI verte obligatoire ; réaligner `main` ou l'abandonner officiellement.

---

## 2. Constats Majeurs — cohérence fonctionnelle

| # | Constat | Preuve | Correction |
|---|---|---|---|
| M1 | **Circuit budgétaire factice.** Les boutons Approuver, Rejeter, Demander des infos et Brouillon affichent `alert('Fonctionnalité … à implémenter')` | `templates/finance/budget/approve.html:229`, `request_detail.html:348,362,376`, `request_list.html:235,242`, `request_create.html:289` | Implémenter le workflow (vue POST, rôle trésorier, audit log) **ou retirer les boutons** dès aujourd'hui |
| M2 | **Notifications push fantômes.** L'app Flutter embarque `firebase_messaging` et enregistre les jetons (`RegisterDeviceView`), mais le serveur renvoie `'Push notifications not implemented yet'` | `apps/communication/notification_service.py:234`, `eebc_mobile/pubspec.yaml:33` | Implémenter FCM ou retirer la demande de permission push côté mobile |
| M3 | **Notifications quotidiennes probablement à l'arrêt** depuis la sortie de Render (anniversaires, rappels, absences). Aucune preuve de la Scheduled Task Coolify | `SUIVI_POST_MIGRATION.md` §2 | Créer la tâche, l'exécuter, ajouter une sonde « dernière exécution » |
| M4 | **Statuts WhatsApp ignorés.** `SMSLog` affiche « envoyé » pour un message jamais délivré ; 0 membre sur 205 a un numéro WhatsApp | `SUIVI_POST_MIGRATION.md` §5-6 | Traiter les statuts du webhook ; masquer le canal tant qu'il n'a aucun destinataire |
| M5 | **Webhook WhatsApp en fail-open.** La signature n'est vérifiée que si `META_WHATSAPP_APP_SECRET` est défini, alors que sa valeur par défaut est vide | `apps/communication/views.py:684`, `docker-compose.coolify.yml` | Refuser (403) si le secret manque |
| M6 | **Prévisualisation d'événement simulée** (« simulation - à implémenter avec une vraie API ») | `templates/events/partials/event_modal.html:47` | Brancher sur le partial HTMX existant |
| M7 | **Deux API superposées.** `api/views.py` (historique) et `api/security_views.py` (correctif en héritage) coexistent ; dons et profil passent encore par la version historique | `apps/api/urls.py:22-26` | Fusionner et supprimer la version non sécurisée |
| M8 | **Identité de l'organisme incohérente.** Le site et les reçus disent « Baptiste de **Cabassou** », l'admin Jazzmin et le README disent « de **Cayenne** », et le `<title>` dit « Cayenne & Macouria » | `apps/core/church.py:24`, `settings/base.py:611`, `README.md:1` | Une seule source (`church.py`) partout, validée par l'église |
| M9 | ~~Exports avec `NotImplementedError`~~ **Faux positif** : ce sont des classes de base abstraites, toutes les vues concrètes les implémentent | `apps/core/export_views.py` | Aucune |
| M10 | **Mobile figé.** Dernier commit en mai 2026, 2 fichiers de test pour 62 fichiers Dart, fichiers Firebase absents | `git log -- eebc_mobile` | Décider : publier et maintenir, ou geler officiellement |

---

## 3. Constats Majeurs — UX/UI et « effet IA »

Ce qui suit est exactement ce qu'un client perçoit comme « fait à la va-vite par IA ».

### Imagerie

- **Neuf illustrations bibliques générées par IA** (`images/*.png`, de 2,0 à 2,85 Mo chacune, ~22 Mo au total) : rendu hyperréaliste dramatique et anatomie fantaisiste (la « baleine » de Jonas a une mâchoire de requin). C'est le marqueur IA le plus visible du produit.
- Le visuel d'accueil est une **Bible en PNG détouré posée sur une carte en verre** avec un fond étoilé : le gabarit de landing page générique par excellence.
- **Aucune photo réelle** de l'église, des cultes ou de la communauté. Pour une église locale, c'est le défaut qui coûte le plus en crédibilité.
- ~~La section des histoires bibliques affiche deux fois « Abraham et Isaac »~~ : faux positif, c'est le panneau de scène plus la carte active, par conception.
- Le logo pèse 260 Ko en PNG. Aucun `favicon.ico` (404 à chaque visite).

### Système visuel

- **12 feuilles CSS, 8 826 lignes**, aux noms qui racontent des refontes successives jamais consolidées : `luxe-design.css`, `eebc-refined.css`, `eebc-ux.css`, `home-animations.css` (70 Ko), `animated-verse-banner.css`, `themes.css`…
- **447 couleurs hexadécimales distinctes, 246 dégradés, 351 `!important`** : il n'y a pas de charte, il y a des couches.
- **Quatre familles de polices web** (Poppins, Outfit, Playfair Display, JetBrains Mono), plus Georgia et Helvetica dans les documents.
- **Icônes :** Bootstrap Icons est utilisé partout (1 937 usages), ce qui est cohérent. En revanche, **103 icônes `fas fa-*` réparties dans 16 templates n'apparaissent jamais**, car Font Awesome n'est chargé nulle part (confirmations de suppression, formulaires utilisateurs, moniteurs, inventaire).
- **119 emojis dans 41 templates** (« Bienvenue, admin 👋 », « 🎉 Félicitations ! », « 📅 Événement à venir »), y compris dans des documents officiels.
- **Tableau de bord générique :** quatre tuiles KPI à pastilles colorées (bleu, vert, orange, violet), toutes à « 0 » sur une base vide, puis une pile de cartes « Aucun … récent ». Aucune hiérarchie ne dit au pasteur ou au trésorier ce qu'il doit faire aujourd'hui.

### Textes et cohérence

- **Bandeau cookies contradictoire :** il affirme « aucun cookie tiers » et « cookies strictement nécessaires », mais propose « Refuser / Tout accepter » alors qu'il n'y a rien à accepter. En parallèle, la page charge `fonts.googleapis.com` et `fonts.gstatic.com`, soit un transfert d'IP vers Google que le texte nie. Correction : auto-héberger les polices et remplacer le bandeau par une simple mention.
- **Captures du guide utilisateur cassées :** `docs/screenshots/02-dashboard.png` montre la page sans CSS, avec des icônes vides et des puces HTML brutes. Si ce guide a été remis au client, il a sous les yeux la preuve d'un produit non fini.

### Parcours

- Le menu latéral reproduit l'organigramme technique (Club biblique, Vie d'église, Trésorerie…) et non les tâches réelles (« faire l'appel du dimanche », « enregistrer une offrande », « éditer un reçu »).
- Les actions irréversibles reposent sur `confirm()` et `alert()` natifs du navigateur (finance/budget) au lieu de modales cohérentes.

---

## 4. Qualité, process et documentation

| # | Constat | Preuve |
|---|---|---|
| Q1 | Couverture de **27,8 %** (rapport local du 8 décembre). `dashboard` et `public` n'ont aucun test, `api` (2 964 lignes) un seul fichier | `coverage.xml`, comptage par app |
| Q2 | Vues de 1 000 à 1 650 lignes (`finance/views.py` : 1 658) | `wc -l apps/*/views.py` |
| Q3 | **Traces d'outils IA dans le code :** 50 références `Requirements: 18.1, 18.2…` issues de specs Kiro ; dossiers `.kiro/`, `.skill/` et `.plan/` versionnés ; trois identités d'auteur plus un bot | `apps/core/tasks.py:28`, `git log` |
| Q4 | **96 commits le 29 août 2026** : un rythme qui reflète de la génération en rafale, pas des changements revus | `git log --date=short` |
| Q5 | **82 fichiers Markdown** dont 32 archivés, trois versions du guide utilisateur (`GUIDE_UTILISATEUR.md`, `_v2`, `_COMPLET` + `.docx`) | `docs/` |
| Q6 | **`LIRE_DABORD.md` est faux et dangereux** : il annonce « Score 82 %, GO PRODUCTION, Budget €2,320 » et renvoie vers quatre fichiers qui n'existent pas. `AGENTS.md` et le README renvoient vers `DEPLOY.md` et `render.yaml`, supprimés | `LIRE_DABORD.md`, vérification `ls` |
| Q7 | PDF d'exemple, `.coverage`, `htmlcov/` et `db.sqlite3` à la racine (ignorés par git, mais présents dans le dossier de travail et parfois partagés) | racine du dépôt |
| Q8 | Chemin Twilio mort dans `notification_service.py` | `SUIVI_POST_MIGRATION.md` §6 |

---

## 5. Validations faites

- Contrôle d'accès des vues web : analyse AST de `apps/*/views*.py`. Toutes les vues portent un décorateur d'authentification ou de rôle, sauf login, logout, `shared_access` (lien partagé, voulu) et des helpers privés.
- Annuaire API : `SecureMemberViewSet` restreint bien les champs sensibles aux rôles autorisés et retire la recherche par téléphone ou email.
- Webhook Stripe : signature `construct_event` et idempotence sur `stripe_session_id` (`apps/finance/stripe_service.py:258,308`).
- JWT : accès 30 min, refresh 7 jours, rotation et blacklist activées. Throttling DRF actif.
- Image Docker : utilisateur non root, contrôle WeasyPrint et `check` au build, `check --deploy` au démarrage.
- Rendu réel du site public en local : hôtes externes chargés (Google Fonts uniquement), titres, boutons et images inspectés.

## 6. Non vérifié (risques résiduels)

- **Les tests n'ont pas été lancés** pendant cet audit ; je me suis appuyé sur le rapport de couverture local existant.
- C3 (API dons) est établi par lecture du code, pas reproduit par une requête.
- L'état réel de Coolify (sauvegardes, Scheduled Tasks, certificat Let's Encrypt, firewall) n'est pas visible depuis le dépôt : seuls les runbooks l'indiquent comme non fait.
- L'application interne `/app` n'a pas été parcourue connectée. Le jugement UI repose sur le code, les captures de `docs/screenshots` et le site public.
- Mobile : ni `flutter analyze` ni `flutter test` lancés.

---

## 7. Plan d'action priorisé

### Critique — cette semaine

| Action | Effort | Réf. |
|---|---|---|
| Fusionner `feat/sauvegarde-postgres-coolify`, activer la sauvegarde Coolify, copie chiffrée hors netcup, **une restauration réelle chronométrée** | 1 j | C1 |
| Exporter les médias Cloudinary vers un bucket S3 versionné (rclone ou API Admin), puis planifier l'opération | 0,5 j | C1 |
| Séquestrer les secrets de production dans un coffre partagé avec l'église | 0,5 h | C1 |
| Chiffrer puis supprimer les `.dump` du VPS | 0,5 h | C2 |
| Corriger l'API dons et profil, avec tests de non-régression | 0,5 j | C3 |
| Registre de violation pour la perte de données, décision CNIL avec l'église | 0,5 j | C4 |
| Rétablir la CI, rendre les tests bloquants avant déploiement, protéger `develop` | 0,5 j | C5 |
| Retirer immédiatement les boutons « à implémenter » (budget) et la demande de permission push | 1 h | M1, M2 |

### Majeur — 2 à 4 semaines

| Action | Effort | Réf. |
|---|---|---|
| Implémenter le circuit budgétaire (approbation, rejet, demande d'informations, brouillon) avec audit log | 2-3 j | M1 |
| Scheduled Task de notifications, avec sonde de dernière exécution | 0,5 j | M3 |
| Webhook WhatsApp en fail-closed, traitement des statuts de livraison | 1 j | M4, M5 |
| Fusionner les deux couches d'API, puis supprimer `api/views.py` historique | 1-2 j | M7 |
| RGPD mineurs : consentement parental tracé, accès restreint aux notes médicales, durée de conservation et purge annuelle, mention d'information | 2-3 j | C4 |
| **Refonte visuelle ciblée** : une seule feuille de tokens (couleurs, espacements, 1 police texte + 1 police titre auto-hébergées), suppression des 11 autres feuilles, remplacement des 103 icônes FA par Bootstrap Icons | 4-5 j | §3 |
| **Remplacer les illustrations IA** par 10 à 15 vraies photos de l'église (séance photo d'un dimanche), en WebP de 200 Ko maximum | 1 j + photographe | §3 |
| Tableau de bord par rôle orienté tâches (« 3 reçus à éditer », « appel de dimanche non fait ») | 3 j | §3 |
| Unifier l'identité de l'organisme (Cabassou ou Cayenne) | 1 h | M8 |
| Décider du sort du mobile : publier et maintenir, ou geler | décision | M10 |

### Polish — ensuite

- Retirer les emojis des écrans de gestion et des documents ; réécrire les micro-textes avec la voix de l'église (« Bonjour Pasteur Jean », pas « Bienvenue, admin 👋 »).
- Remplacer `alert()` et `confirm()` par des modales uniformes.
- Bandeau cookies : une simple mention, sans « Tout accepter ».
- Ajouter un favicon, réduire le logo en SVG.
- Refaire les captures du guide utilisateur et fusionner les trois versions du guide.
- Supprimer `LIRE_DABORD.md`, corriger `AGENTS.md` et le README, retirer les références `Requirements: x.y` du code, sortir `.kiro/`, `.skill/` et `.plan/` du dépôt livré.
- Découper `finance/views.py` et les autres vues de plus de 1 000 lignes au fil des corrections.

---

## 8. Architecture de sauvegarde cible

Objectifs à **écrire dans le contrat** avec l'église :

- **RPO 1 h** (au pire une heure de saisie perdue) ;
- **RTO 4 h** (service rétabli en une demi-journée).

```
               VPS netcup (Coolify)
  ┌────────────────────────────────────────────┐
  │ PostgreSQL ──pg_dump -Fc toutes les heures──┼──► [1] local : 48 h (restauration rapide)
  │                                             │
  │ backup_encrypt_upload.sh (age, clé publique)┼──► [2] S3 n° 1 (UE, autre fournisseur que netcup)
  │                                             │       versioning + Object Lock 30 j (immuable)
  │                                             │       rétention 30 j / 12 mois (un dump par mois)
  │ Snapshot VPS netcup hebdomadaire ───────────┼──► [3] machine entière (Coolify, config, proxy)
  └────────────────────────────────────────────┘
  Cloudinary ──rclone / API Admin, nuit ────────────► [2] même bucket, préfixe media/, versionné
  S3 n° 1 ──réplication hebdomadaire ───────────────► [4] S3 n° 2 (autre fournisseur, autre compte)
  Secrets (.env Coolify) ─────────────────────────────► coffre partagé église + prestataire
```

Règles :

1. **3-2-1-1-0** : 3 copies, 2 supports, 1 hors site, 1 immuable (Object Lock), **0 erreur à la restauration testée**.
2. **Chiffrement côté client** (`age`) avant envoi. La clé privée n'est **pas** sur le VPS ; elle est conservée dans le coffre, en deux exemplaires.
3. **Surveillance par « homme mort »** : chaque envoi réussi notifie une sonde (Healthchecks.io ou Uptime Kuma). Sans notification depuis 2 h, alerte email et SMS au prestataire **et** à un référent de l'église.
4. **Restauration automatique mensuelle** (`restore_postgres_check.sh`) dans un conteneur isolé : comptage des tables clés (membres, transactions, reçus), rapport envoyé par email. **Exercice manuel trimestriel** chronométré, consigné dans un journal.
5. **Pour aller plus loin** (RPO de quelques minutes) : archivage WAL continu (WAL-G ou pgBackRest) vers le même bucket. Inutile tant que l'église saisit peu ; à reconsidérer si les dons en ligne montent en volume.
6. **Plan de reprise écrit** (une page) : qui appeler, où sont les clés, commandes de restauration, vérifications, communication aux membres. Une personne de l'église doit pouvoir le suivre avec le prestataire au téléphone.
7. **Transparence** : un rapport mensuel d'une ligne au client (« 720 sauvegardes, dernière restauration testée le 3, OK ») rétablit la confiance plus vite qu'une refonte.

Coût indicatif : moins de 10 € par mois pour quelques Go sur deux fournisseurs S3 européens.

---

## 9. Correctifs appliqués (20 décembre 2026)

Branche `fix/audit-cto-2026-12`, issue de `origin/develop`, **non committée et non poussée** à la rédaction de cette section.

| Réf. | Correctif | Preuve |
|---|---|---|
| C1 | Sauvegarde **3-2-1-1-0** outillée : deux destinations S3 de fournisseurs distincts avec clés séparées, verrou Object Lock COMPLIANCE, sondes « homme mort », RPO 1 h ; **sauvegarde des médias** (`export_media_archive` + `deploy/backup_media.sh`) ; **contrôle de restauration mensuel automatique** (`deploy/verify_offsite_backup.sh`) ; runbook § 0 et checklist mis à jour | `apps/core/test_export_media_archive.py`, simulations des scripts avec faux `aws` et faux `docker` |
| C3 | API dons : `PUT`, `PATCH` et `DELETE` fermés ; rattachement par email réservé aux dons sans fiche membre et jamais sur un email vide ; email non modifiable en libre-service (API et web) | `apps/api/tests.py` (4 tests ajoutés) |
| C4 | Données de santé des mineurs : accord du responsable légal obligatoire et horodaté, effacement automatique un an après la fin d'inscription (`purge_health_data`) | `apps/core/test_health_consent.py` (8 tests) |
| M1 | Circuit budgétaire réel : approuver (montant borné), rejeter (motif obligatoire), demander des précisions (notification au demandeur), rejet d'un budget soumis, journal d'audit ; boutons factices et template mort supprimés | `apps/finance/test_budget_request_review.py` (9 tests) |
| M2 | Push FCM réel (API HTTP v1), activé par `FIREBASE_SERVICE_ACCOUNT_JSON`, jetons morts désactivés, canal ajouté quand l'app est installée | `apps/communication/test_push.py` (4 tests) |
| M4, M5 | Webhook WhatsApp fail-closed, jeton de vérification comparé en temps constant, statuts de remise appliqués à `SMSLog` sans régression | `apps/communication/test_whatsapp_webhook.py` (6 tests) |
| M6 | Modale d'événement « simulée » supprimée (template mort) | — |
| M8 | Identité unifiée sur « Église Évangélique Baptiste de Cabassou » (admin, README) | — |
| § 3 | 103 icônes Font Awesome invisibles converties en Bootstrap Icons ; emojis retirés des écrans, emails et PDF (icônes à la place dans l'application) ; script de débogage `console.log` retiré de la liste des membres ; bandeau cookies réduit à une information ; favicon ; images d'accueil 22 Mo → 1,2 Mo (WebP) ; logo 260 Ko → 76 Ko | revue des templates |
| Profil | Le téléversement de photo du profil était ignoré (ni champ ni `request.FILES`) et les erreurs de validation n'étaient pas affichées : corrigé | `templates/accounts/profile.html` |
| Q3, Q6 | 50 références `Requirements: x.y` retirées du code ; `LIRE_DABORD.md` réécrit ; renvois vers des fichiers Render supprimés corrigés | — |

### Restent à faire, hors code

- Mise en place sur le VPS (buckets, Object Lock, cron, sondes) puis **restauration réelle constatée**.
- Chiffrer puis supprimer les `.dump` en clair du VPS (C2).
- Registre de violation et décision CNIL avec l'église (C4).
- Facturation GitHub pour rétablir la CI (C5).
- Polices Google Fonts : à auto-héberger (téléchargement des fichiers à valider) ou à remplacer par une pile système.
- Refonte visuelle (une seule feuille de tokens), tableau de bord par rôle, **vraies photos de l'église** à la place des illustrations IA : travail de conception à mener avec le client.

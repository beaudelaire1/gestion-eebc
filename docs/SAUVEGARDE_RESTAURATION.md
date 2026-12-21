# Sauvegarde et restauration (production Coolify) — règle 3-2-1

Ce document est la référence unique pour sauvegarder et restaurer la base de
données et les médias EEBC en production. Il doit permettre de restaurer la base sans
l'auteur de ce document.

Public : la personne qui administre le VPS netcup/Coolify.

---

## 0. Règle 3-2-1-1-0 : ce qui est exigé

Les données d'un précédent serveur ont été perdues faute de sauvegarde. Cette
section fixe l'exigence ; le reste du document dit comment la tenir.

| Exigence | Mise en œuvre | Preuve attendue |
|---|---|---|
| **3** copies de chaque donnée | base en service + dump local Coolify + copie chiffrée chez le fournisseur S3 n° 1 + copie chiffrée chez le fournisseur S3 n° 2 (4 copies pour la base) ; pour les médias : stockage de production + archive locale + les deux S3 | onglet **Executions** de Coolify, `/var/log/eebc-backup.log` |
| **2** supports différents | disque du VPS (bloc) + stockage objet S3 | — |
| **1** copie hors site | deux, chez **deux fournisseurs distincts de netcup et entre eux**, avec des comptes et des clés distincts | `backup_encrypt_upload.sh` échoue si la seconde destination manque |
| **1** copie immuable | Backblaze B2 : Object Lock en mode COMPLIANCE (`BACKUP_OBJECT_LOCK_DAYS=30`) : ni une erreur, ni un rançongiciel, ni le détenteur des clés ne peut effacer une sauvegarde avant 30 jours. Cloudflare R2 : règle de rétention du bucket, qui bloque les suppressions mais qu'un administrateur du compte Cloudflare peut retirer (§ 4.5) | B2 : en-tête `x-amz-object-lock-retain-until-date` ; R2 : suppression refusée (HTTP 409 `ObjectLockedByBucketPolicy`) |
| **0** erreur à la restauration | contrôle **automatique mensuel** qui télécharge la dernière copie hors site, la déchiffre, compare son empreinte SHA-256 à celle jointe à l'envoi (AES-CBC n'authentifie pas le contenu : sans elle, un fichier altéré pourrait passer) et la restaure dans une base jetable (`deploy/verify_offsite_backup.sh`) + exercice manuel trimestriel chronométré | sonde de restauration verte, journal § 8 |

Objectifs de reprise, à inscrire au contrat avec l'église :

- **RPO 1 h** : dump Coolify **toutes les heures** et copie hors site à chaque
  dump. La base pèse quelques Mo : le coût est négligeable.
- **RTO 4 h** : délai entre la décision de restaurer et le service rétabli,
  mesuré lors de l'exercice trimestriel.

Supervision : chaque script nourrit une sonde « homme mort »
(Healthchecks.io ou Uptime Kuma, en mode *push*). Une sonde qui ne reçoit pas
son ping à l'heure prévue alerte **le prestataire et un référent de l'église**
par email et SMS. Une sauvegarde qui s'arrête en silence est le mode de panne
le plus courant : c'est lui que la sonde rend visible.

| Sonde | Variable | Période attendue | Tolérance |
|---|---|---|---|
| Copie hors site de la base | `BACKUP_HEALTHCHECK_URL` | 1 h | 30 min |
| Copie hors site des médias | `BACKUP_MEDIA_HEALTHCHECK_URL` | 24 h | 2 h |
| Contrôle de restauration | `BACKUP_RESTORE_HEALTHCHECK_URL` | 31 jours | 2 jours |

En complément, activer les **snapshots netcup** hebdomadaires du VPS : ils
couvrent ce que les dumps ne couvrent pas (configuration Coolify, proxy,
pare-feu), mais ne remplacent aucune des copies ci-dessus (même fournisseur,
cohérence « crash » seulement).

---

## 1. Recommandation

**Mécanisme retenu : les sauvegardes moteur de Coolify sur la ressource
PostgreSQL, complétées par une copie chiffrée hors site
(`deploy/backup_encrypt_upload.sh`).**

**Mécanisme écarté : toute sauvegarde pilotée par l'application** (commande
`backup_db`, tâche Celery `backup_database_task`, script historique
`backup_database.sh`).

### Pourquoi

| Critère | Coolify natif | Commande/tâche applicative | Cron externe maison |
|---|---|---|---|
| Survit à une application cassée | Oui, la ressource PostgreSQL a son propre cycle de vie | Non : si le web ou le worker ne démarre pas, plus de sauvegarde — au moment précis où elle est vitale | Oui |
| Survit au redéploiement | Oui, écrit sur le VPS hors conteneur applicatif | Non : `BASE_DIR/backups` est dans la couche inscriptible du conteneur, et `docker-compose.coolify.yml` ne déclare aucun volume | Oui |
| Version de `pg_dump` alignée sur le serveur | Oui, exécuté dans la ressource PostgreSQL | Non : le `Dockerfile` n'installe pas `postgresql-client`, `pg_dump` est absent de l'image | À maintenir à la main |
| Code à maintenir et tester | Aucun | Oui, dans le chemin critique de l'app | Oui |
| Planification | Intégrée, avec journal d'exécutions | Exige Celery Beat, que `AGENTS.md` interdit d'activer | Cron système |
| Rétention | Intégrée, séparée local/distant | À écrire | À écrire |
| Chiffrement côté client | **Non, limite réelle** | À écrire | Possible |

Le point décisif est le deuxième : une sauvegarde qui vit dans le conteneur
applicatif, sur le même VPS que la base, ne protège ni d'une perte du serveur,
ni d'un redéploiement. Ce n'est pas une sauvegarde, c'est une copie.

Le seul point où Coolify est insuffisant est le chiffrement. La section 6 le
traite au lieu de l'ignorer : la base contient des données membres, dont des
mineurs.

### Décision sur Celery Beat

`AGENTS.md` interdit d'activer Celery Beat en production tant que le schedule
historique n'a pas été revu, à cause des tâches de sauvegarde locale. **La
partie sauvegarde de cette revue est faite** : les entrées
`daily-database-backup` et `cleanup-backup-directory` ont été retirées de
`gestion_eebc/celery.py`, avec le constat en commentaire, et un test verrouille
leur absence (`apps/core/test_backup_db_command.py`).

Beat n'est pas activé pour autant : les autres tâches historiques du schedule
(notifications, reçus fiscaux, nettoyage de logs) n'ont pas été revues ici.
L'interdiction de `AGENTS.md` reste valable pour elles.

---

## 2. Ce qui existait avant, et pourquoi ça ne protégeait rien

Constats de la revue, à connaître pour ne pas les réintroduire.

1. **`apps/core/tasks.py::backup_database_task`** (planifiée à 2 h) écrivait
   `pg_dump` dans `BASE_DIR/backups`. Aucun volume n'est déclaré dans
   `docker-compose.coolify.yml` : le fichier était perdu au redéploiement
   suivant, et restait sur le même VPS que la base.
2. **`pg_dump` est absent de l'image de production.** Le `Dockerfile`
   n'installe pas `postgresql-client`. La tâche échouait donc avant d'écrire un
   octet, sur un `FileNotFoundError`.
3. **`backup_db` masquait ses échecs.** La commande attrapait l'exception,
   écrivait sur stderr et retournait normalement, donc avec un code de retour 0.
   Une Scheduled Task Coolify qui l'appelait serait apparue **verte
   indéfiniment sans produire aucun fichier**. Corrigé : la commande lève
   maintenant `CommandError`.
4. **Le bouton « sauvegarde manuelle » de l'admin Django**
   (`apps/core/admin.py`, via `manual_backup_task`) dépend du worker Celery et
   du même `pg_dump` absent. Il échoue en production. L'échec est visible dans
   la liste des `DatabaseBackup`, mais ce bouton ne doit pas être pris pour la
   sauvegarde de production.
5. **`backup_database.sh`** (racine du dépôt) est antérieur à la migration : il
   parle de Render, écrit dans `./backups`, et son envoi S3 est conditionné à
   `command -v aws`, absent de l'image — l'envoi était donc silencieusement
   ignoré. Le fichier est conservé pour le rollback Render, pas pour la
   production Coolify.

---

## 3. Périmètre : ce qui est sauvegardé, ce qui ne l'est pas

| Donnée | Couvert ? | Par quoi |
|---|---|---|
| Base PostgreSQL (membres, familles, finances, documents, journaux d'audit) | **Oui** | Sauvegardes Coolify + copie chiffrée hors site |
| Médias (photos, pièces jointes, PDF stockés) | **Oui** | `deploy/backup_media.sh` chaque nuit, mêmes deux destinations chiffrées — voir ci-dessous |
| Redis (cache, sessions, file Celery) | **Non, volontairement** | Données reconstructibles. Conséquence d'une perte : déconnexion des sessions et tâches en file perdues, pas de perte de données métier |
| Variables d'environnement et secrets | **Hors scripts** | Export des variables Coolify et de `/etc/eebc-backup.env` dans un coffre (gestionnaire de mots de passe) partagé entre le prestataire et l'église, mis à jour à chaque changement |

### Médias : sauvegardés à part, chaque nuit

La base ne contient que les **chemins** des fichiers. Restaurer la base sans
les médias donne une application cohérente avec des images et des pièces
jointes manquantes. Cloudinary ou S3 assurent la durabilité de leurs disques,
pas une protection contre une **suppression** côté EEBC ni contre la perte du
compte.

`deploy/backup_media.sh` demande au conteneur web une archive de **tous les
médias référencés par la base** (`manage.py export_media_archive`, qui lit chaque
fichier par le stockage de son champ : Cloudinary « image » ou « raw » pour les
documents, S3 ou disque), la garde en local (3 dernières), puis la
chiffre et l'envoie vers les deux destinations S3, sous le préfixe
`eebc/media`. L'archive contient un `MANIFEST.json` : nombre de fichiers
référencés, archivés, et liste des fichiers **référencés mais introuvables**.
Avec `--strict`, un seul fichier introuvable fait échouer la sauvegarde : c'est
un incident de données à examiner, pas un détail.

Les fichiers Excel déposés pour un import (`ImportLog.file_path`) sont hors champ
et listés dans `skipped` : ils sont écrits sur le disque du conteneur, lus une
seule fois et effacés à chaque redéploiement.

Restaurer les médias : déchiffrer l'archive (`openssl enc -d …`, voir § 6),
l'extraire, puis recopier le dossier `media/` vers le stockage (Cloudinary :
réimport ; S3 : `aws s3 sync media/ s3://<bucket>/<AWS_LOCATION>/`).

---

## 4. Mise en place dans Coolify, pas à pas

### 4.1 Créer le stockage S3

Le bucket doit exister chez le fournisseur **avant** de le déclarer : Coolify
valide la connexion en listant le bucket.

1. Chez le fournisseur S3 compatible, créer un bucket **privé** dédié aux
   sauvegardes (ne pas réutiliser le bucket des médias : il est servi au
   public).
2. Créer une paire de clés limitée à ce bucket. Ne pas réutiliser les clés
   `AWS_ACCESS_KEY_ID` des médias.
3. Activer le chiffrement au repos et le versioning du bucket si le
   fournisseur le propose.
4. Dans Coolify : **Storage** → **New storage**, type **S3**.
5. Renseigner **Name**, **Bucket**, **Region**, **Access Key**, **Secret Key**,
   puis **Protocol** / **Host** / **Port** / **Path** pour l'endpoint si le
   fournisseur n'est pas AWS.
6. Laisser **Skip TLS certificate verification** désactivé. L'activer rendrait
   la copie des sauvegardes interceptable.
7. **Validate Connection & Continue**.

### 4.2 Planifier la sauvegarde de la ressource PostgreSQL

1. Ouvrir la ressource PostgreSQL du projet, onglet **Backups**.
2. **+ Add** à côté de **Database backups**, saisir la fréquence, puis **Add
   schedule**. Saisir `5 * * * *` : un dump à chaque heure, condition du RPO
   d'une heure (§ 0). **Vérifier le fuseau réel du serveur** : le
   champ **Timezone** de Coolify est en lecture seule et indique ce qui sera
   réellement appliqué.
3. Ouvrir le schedule, onglet **General** :
   - **Enable backup** activé.
   - **Database selection** : **Specific databases**.
   - **Databases to back up** : **`postgres`**.

   > **Piège à ne pas rater.** La base applicative EEBC s'appelle littéralement
   > `postgres`, base de maintenance par défaut de l'image — voir
   > `DEPLOY_COOLIFY.md` § 15. Saisir `eebc_db` sauvegarderait une base
   > inexistante. Vérifier avec :
   > ```bash
   > docker exec <CONTENEUR_PG> sh -c 'psql -U "$POSTGRES_USER" -lAt' | cut -d"|" -f1
   > ```

   Choisir **Specific databases** plutôt que **All databases** est délibéré :
   une base unique est dumpée au format `pg_dump --format=custom`, qui se
   restaure dans une base jetable. **All databases** produit un `pg_dumpall`
   gzippé qui recrée bases et rôles, et ne peut donc pas être vérifié sans une
   instance PostgreSQL jetable complète.
   - **Timeout** : 3600 s convient tant que la base est petite.
4. Onglet **S3 storage** : sélectionner le stockage créé en 4.1, activer
   **Enable S3**, puis **Save changes**.
5. Laisser **Local copy** sur la conservation locale (ne pas choisir **Delete
   after S3 upload**) : la copie locale sert de restauration rapide, et
   `deploy/backup_encrypt_upload.sh` s'appuie sur elle.
6. **Back up now**, puis vérifier dans **Executions** que l'exécution est
   réussie et que la taille du fichier est **non nulle**.

> Coolify saute une sauvegarde planifiée si la base est arrêtée au moment du
> déclenchement. Après une maintenance qui arrête la base, vérifier
> **Executions**.

### 4.3 Programmer la copie chiffrée hors site

Sur le VPS, en root (voir section 6 pour les variables) :

```bash
install -m 0750 /chemin/du/depot/deploy/backup_encrypt_upload.sh /usr/local/sbin/
install -m 0600 /dev/null /etc/eebc-backup.env
# puis renseigner /etc/eebc-backup.env (voir section 6)
```

Crontab root. Le dump Coolify est planifié **toutes les heures** (`5 * * * *`,
champ *Frequency* du schedule) ; la copie chiffrée part 20 minutes après :

```cron
25 * * * * set -a; . /etc/eebc-backup.env; set +a; /usr/local/sbin/backup_encrypt_upload.sh >> /var/log/eebc-backup.log 2>&1
```

Avec une copie par heure, réduire la fraîcheur tolérée : `BACKUP_MAX_AGE_HOURS=2`.

Le script sort en code non nul à la moindre anomalie : dump absent, dump de
moins de 4 Ko, dump vieux de plus de 2 jours, chiffrement non réversible, ou
taille distante différente de la locale. C'est ce code de retour qu'il faut
surveiller — pas la présence du fichier.

### 4.4 Programmer la sauvegarde des médias

```bash
install -m 0750 /chemin/du/depot/deploy/backup_media.sh /usr/local/sbin/
```

Ajouter `EEBC_WEB_CONTAINER=<nom du conteneur web>` à `/etc/eebc-backup.env`.
Le nom change à chaque redéploiement Coolify si la ressource est recréée :
le vérifier après une modification de la ressource.

```cron
15 3 * * * set -a; . /etc/eebc-backup.env; set +a; /usr/local/sbin/backup_media.sh >> /var/log/eebc-backup.log 2>&1
```

### 4.5 Créer les deux destinations et l'immuabilité

Choix retenu : **Backblaze B2** (région EU Central) en destination n° 1 et
**Cloudflare R2** (juridiction UE) en destination n° 2. Deux fournisseurs,
deux comptes, deux jeux de clés, tous deux distincts de netcup.

Les deux ne verrouillent pas de la même façon, d'où un réglage par
destination (`BACKUP_S3_LOCK`, `BACKUP_S3_SECONDARY_LOCK`) :

| | Backblaze B2 | Cloudflare R2 |
|---|---|---|
| Mécanisme | S3 Object Lock, mode COMPLIANCE, posé par le script sur chaque objet | « Bucket lock rules » : règle de rétention du bucket. R2 refuse les en-têtes S3 Object Lock |
| Réglage | `BACKUP_S3_LOCK=object` | `BACKUP_S3_SECONDARY_LOCK=bucket` |
| Qui peut lever le verrou | personne avant l'échéance, pas même le propriétaire du compte | un administrateur du compte Cloudflare, en supprimant la règle |

La copie réellement immuable est donc celle de B2. R2 protège d'une erreur,
d'un script défaillant ou d'une clé d'accès volée, mais pas d'un vol du compte
Cloudflare lui-même : protéger ce compte par une double authentification.

**Backblaze B2**

1. Compte créé en région **EU Central** (la région se choisit à
   l'inscription).
2. Bucket **privé**, **Object Lock activé à la création**. Pas de rétention
   par défaut : le script pose 30 jours sur chaque objet.
3. Clé d'application (*Application Key*) limitée à ce bucket, en lecture et
   écriture. La clé principale (*master key*) est refusée par l'API S3.
4. Règle de cycle de vie : supprimer les versions de plus de 400 jours.

**Cloudflare R2**

1. Bucket créé avec la juridiction **EU** (*Specify jurisdiction*). Elle ne
   se change plus ensuite, et l'endpoint S3 contient alors `.eu.`.
2. *Settings* > *Bucket lock rules* > *Add rule* : préfixe vide, 30 jours.
3. Règle de cycle de vie : supprimer les objets de plus de 400 jours.
4. Jeton d'API R2 *Object Read & Write* limité à ce bucket. Le jeton d'API
   Cloudflare du compte n'a rien à faire sur le VPS.

**Configuration** dans `/etc/eebc-backup.env` (jamais dans Coolify : ces clés
servent à la tâche cron de l'hôte, pas à l'application exposée à Internet) :

```sh
# n° 1 : Backblaze B2
BACKUP_S3_BUCKET='<nom du bucket B2, pas son identifiant>'
BACKUP_S3_ENDPOINT='https://s3.eu-central-003.backblazeb2.com'
AWS_DEFAULT_REGION='eu-central-003'
AWS_ACCESS_KEY_ID='<keyID>'
AWS_SECRET_ACCESS_KEY='<applicationKey>'
BACKUP_S3_LOCK=object

# n° 2 : Cloudflare R2
BACKUP_S3_SECONDARY_BUCKET='eebc-backup'
BACKUP_S3_SECONDARY_ENDPOINT='https://<ID_DE_COMPTE>.eu.r2.cloudflarestorage.com'
BACKUP_S3_SECONDARY_REGION='auto'
BACKUP_S3_SECONDARY_ACCESS_KEY_ID='<Access Key ID du jeton R2>'
BACKUP_S3_SECONDARY_SECRET_ACCESS_KEY='<Secret Access Key du jeton R2>'
BACKUP_S3_SECONDARY_LOCK=bucket

BACKUP_OBJECT_LOCK_DAYS=30
```

La région et le numéro d'endpoint B2 (`eu-central-003` ci-dessus) sont ceux
affichés sur la page du bucket.

### 4.6 Brancher les sondes et le contrôle mensuel

1. Créer les trois sondes du § 0 et renseigner leurs URLs :

```sh
BACKUP_HEALTHCHECK_URL='https://hc-ping.com/<uuid-base>'
BACKUP_MEDIA_HEALTHCHECK_URL='https://hc-ping.com/<uuid-medias>'
BACKUP_RESTORE_HEALTHCHECK_URL='https://hc-ping.com/<uuid-restauration>'
EEBC_PG_CONTAINER='<conteneur PostgreSQL>'
```

2. Installer et planifier le contrôle de restauration :

```bash
install -m 0750 /chemin/du/depot/deploy/verify_offsite_backup.sh /chemin/du/depot/deploy/restore_postgres_check.sh /usr/local/sbin/
```

```cron
30 4 1 * * set -a; . /etc/eebc-backup.env; set +a; /usr/local/sbin/verify_offsite_backup.sh >> /var/log/eebc-backup.log 2>&1
```

Le contrôle télécharge la dernière copie de la destination **secondaire**
(celle qui reste quand tout le reste est perdu), la déchiffre, la restaure dans
`eebc_restore_monthly`, vérifie le schéma Django, puis supprime la base.

---

## 5. Rétention

Décidée explicitement, pas laissée par défaut.

| Emplacement | Réglage | Valeur | Raison |
|---|---|---|---|
| VPS (Coolify) | **Days to keep** | 7 | Restauration rapide d'une erreur récente, sans remplir le disque du VPS |
| VPS (Coolify) | **Maximum storage (GB)** | 5 | Garde-fou : un disque plein casse PostgreSQL *et* les sauvegardes |
| S3 (Coolify) | **Days to keep** | 30 | Copie hors VPS non chiffrée, gardée courte |
| S3 (copie chiffrée) | `BACKUP_REMOTE_RETENTION_DAYS` | 90 | Une corruption ou une suppression de données peut n'être découverte que des semaines plus tard |
| S3 n° 1 et n° 2 (copies chiffrées, verrouillées) | B2 : `BACKUP_OBJECT_LOCK_DAYS` ; R2 : règle de rétention du bucket ; cycle de vie des deux | 30 j verrouillés, 400 j conservés | L'immuabilité couvre l'erreur humaine et le rançongiciel ; la conservation longue couvre la corruption découverte tard |
| VPS (archives médias) | `MEDIA_LOCAL_KEEP` | 3 | Restauration rapide sans saturer le disque |

La rétention distante est volontairement plus longue que la locale : une
suppression de données découverte tardivement doit encore avoir une copie saine
en amont. Les réglages Coolify (**Backups to keep**, **Days to keep**,
**Maximum storage**) s'appliquent indépendamment au local et à chaque
destination S3, et la suppression se déclenche dès qu'une limite est atteinte.

---

## 6. Chiffrement

### Le problème, nommé

**Coolify ne chiffre pas les sauvegardes côté client.** Sa documentation ne
propose ni passphrase, ni GPG, ni age. Le dump arrive donc **lisible** chez
l'hébergeur du bucket.

La base EEBC contient des noms, adresses, téléphones, situations familiales,
montants de dons, et des données concernant des **mineurs** (app `bibleclub`).
Un dump en clair chez un tiers est une fuite en attente d'un bucket mal
configuré, d'une clé d'accès divulguée, ou d'un incident chez le fournisseur.

### La réponse retenue

`deploy/backup_encrypt_upload.sh` reprend le dernier dump produit par Coolify,
le chiffre en AES-256-CBC (PBKDF2, 600 000 itérations, SHA-512) avec `openssl`,
**vérifie que le fichier chiffré se déchiffre à l'identique**, puis l'envoie
sur S3 et applique la rétention distante.

`openssl` est retenu parce qu'il est présent sur le VPS sans installation.
`age` serait plus simple d'emploi si l'on accepte de l'installer.

Variables dans `/etc/eebc-backup.env`, en `0600`, root seulement :

```sh
BACKUP_PASSPHRASE='...'            # passphrase longue, générée aléatoirement
BACKUP_S3_BUCKET='eebc-backups'
AWS_ACCESS_KEY_ID='...'
AWS_SECRET_ACCESS_KEY='...'
BACKUP_S3_ENDPOINT='https://...'   # si le fournisseur n'est pas AWS
BACKUP_REMOTE_RETENTION_DAYS=90
```

**Aucun de ces secrets ne figure dans le dépôt**, et aucun ne doit y figurer.
Côté application, les identifiants de stockage passent par les variables
d'environnement Coolify.

### Ce que ce chiffrement protège, et ce qu'il ne protège pas

- **Protège** la copie distante : sans la passphrase, le fichier est illisible.
- **Ne protège pas** le VPS. La passphrase doit être lisible par le cron pour
  tourner sans surveillance : qui obtient root sur le VPS obtient la
  passphrase. Le chiffrement déplace le risque du stockage tiers vers le VPS,
  il ne le supprime pas.
- **Ne protège pas** de la perte de la passphrase. **Passphrase perdue =
  sauvegardes chiffrées perdues.** La conserver dans un gestionnaire de mots de
  passe, hors du VPS et hors du bucket, et vérifier qu'une deuxième personne de
  confiance peut y accéder.

La copie S3 faite par Coolify lui-même reste en clair. Deux options, à trancher
par l'administrateur :

1. Garder les deux copies (Coolify en clair, 30 jours ; chiffrée, 90 jours) en
   acceptant la copie en clair dans un bucket privé.
2. Désactiver **Enable S3** dans Coolify et ne garder que la copie chiffrée.
   Plus sûr, mais la seule copie hors site dépend alors du cron.

**Recommandation : option 2** une fois le cron vérifié pendant quelques jours.

---

## 7. Restauration : procédure vérifiée

> Une sauvegarde réussie ne prouve que l'existence d'un fichier. Seule une
> restauration prouve la récupérabilité.

### 7.1 Pourquoi ne pas vérifier avec « Import backup » de Coolify

Coolify fournit un **Import backup** sur la page Backups, et il est utile en
cas de sinistre. Mais il restaure **dans la base ouverte**, avec un
avertissement explicite : « An import can overwrite data and credentials ». Il
n'offre pas de base cible jetable pour PostgreSQL.

Vérifier une sauvegarde avec lui reviendrait à écraser la production pour
savoir si la production est récupérable. D'où le script du dépôt.

### 7.2 Vérification dans une base jetable (contrôle périodique)

Sur le VPS :

```bash
docker ps -a --format '{{.Names}} {{.Status}}'        # relever les noms réels
ls -t /data/coolify/backups/**/*                       # dernier dump
```

Puis :

```bash
./deploy/restore_postgres_check.sh \
    --dump /data/coolify/backups/<...>/<dump>.dmp \
    --container <CONTENEUR_PG> \
    --django-container <CONTENEUR_WEB>
```

Pour un fichier chiffré produit par `backup_encrypt_upload.sh` :

```bash
set -a; . /etc/eebc-backup.env; set +a
./deploy/restore_postgres_check.sh --dump <fichier>.enc --decrypt \
    --container <CONTENEUR_PG> --django-container <CONTENEUR_WEB>
```

Le script :

1. déchiffre si nécessaire, et échoue si le fichier est altéré ;
2. détecte le format (gzip, `pg_dump --format=custom`, SQL) et refuse un
   `pg_dumpall` qu'il ne peut pas vérifier proprement ;
3. crée la base jetable `eebc_restore_check` — il refuse `--target-db postgres` ;
4. restaure avec `pg_restore --no-owner --no-privileges`, en transmettant le
   dump par l'entrée standard (rien n'est copié dans le conteneur) ;
5. contrôle le contenu : tables publiques, présence et remplissage de
   `django_migrations`, nombre de lignes dans `accounts_user`,
   `members_member`, `core_site` ;
6. lance `manage.py migrate --check` et `manage.py check` contre la base
   restaurée. `migrate --check` échoue s'il reste une migration à appliquer :
   c'est la preuve que le dump correspond au code déployé ;
7. supprime la base jetable, sauf `--keep`.

Toute anomalie donne un code de retour non nul et une ligne
`ÉCHEC VÉRIFICATION SAUVEGARDE EEBC:`.

**À faire après chaque changement d'infrastructure, et au moins une fois par
trimestre.** Noter la date et le résultat en section 9.

### 7.3 Restauration réelle après sinistre

L'ordre compte : la première étape est de ne pas aggraver la situation.

1. **Suspendre les écritures.** Arrêter le `web` et le `worker` dans Coolify,
   ainsi que les Scheduled Tasks (`run_notifications`), qui continueraient
   d'écrire et d'envoyer des messages aux membres.
2. **Sauvegarder l'état actuel, même dégradé**, avant d'écrire par-dessus :
   **Back up now** sur la ressource PostgreSQL, ou
   ```bash
   docker exec <CONTENEUR_PG> sh -c \
     'pg_dump -U "$POSTGRES_USER" -d postgres --format=custom' > /root/avant-restauration.dmp
   ```
   Sans cette étape, une restauration sur le mauvais dump est définitive.
3. **Choisir le dump** et le vérifier d'abord avec `restore_postgres_check.sh`
   (§ 7.2). Vérifier la version majeure de PostgreSQL : un dump ne se restaure
   pas vers une version majeure antérieure.
   ```bash
   docker exec <CONTENEUR_PG> sh -c 'psql -U "$POSTGRES_USER" -d postgres -c "SHOW server_version"'
   ```
4. **Restaurer**, au choix :
   - *Coolify* : **Backups** → **Import backup**, source **File** (téléversement
     ou chemin serveur) ou **Storage**. Utiliser **Show import command** pour
     relire la commande avant de lancer. Activer **Replace objects that already
     exist** si la base cible contient déjà les objets, sinon l'import échoue.
     Laisser **Keep owners and privileges** désactivé, sauf si les rôles
     existent à l'identique sur la cible.
   - *En ligne de commande*, pour reprendre la main :
     ```bash
     docker exec -i <CONTENEUR_PG> psql -U <USER> -d postgres \
         -c 'DROP SCHEMA public CASCADE; CREATE SCHEMA public;'
     docker exec -i <CONTENEUR_PG> pg_restore -U <USER> -d postgres \
         --no-owner --no-privileges --exit-on-error < <dump>.dmp
     ```
     `DROP SCHEMA public CASCADE` **détruit les données en place**. Ne
     l'exécuter qu'après l'étape 2.
5. **Migrer et contrôler** :
   ```bash
   docker exec <CONTENEUR_WEB> python manage.py migrate
   docker exec <CONTENEUR_WEB> python manage.py check --deploy
   ```
6. **Redémarrer** `web` puis `worker`, et vérifier
   `/healthz/ping/` et `/healthz/lite/`.
7. **Contrôler le métier** avant de rouvrir : connexion, une fiche membre, une
   transaction financière récente, un document.
8. **Réactiver** les Scheduled Tasks, puis **créer une nouvelle sauvegarde**.
9. **Médias** : si les fichiers manquent aussi, les restaurer depuis Cloudinary
   ou le bucket S3 (§ 3). La base seule ne les ramène pas.

---

## 8. Résultat du test de restauration

### 2026-12-07 — restauration vérifiée (hors production)

Conditions : PostgreSQL **18.1** local isolé, schéma EEBC réel construit par
`manage.py migrate` avec `gestion_eebc.settings.prod`, données de semis
(1 site, 1 utilisateur, 5 membres). Dump produit avec les mêmes options que
Coolify pour une base unique : `pg_dump --format=custom` (452 883 octets,
en-tête `PGDMP`).

| Scénario | Attendu | Résultat |
|---|---|---|
| Dump en clair, `--django-local` | restauration + schéma conforme | **OK**, code 0 |
| Dump chiffré, `--decrypt` | déchiffrement puis restauration | **OK**, code 0 |
| Dump tronqué (200 000 / 452 883 octets) | échec détecté | **OK**, code 1, `pg_restore a échoué` |
| Mauvaise passphrase | échec détecté | **OK**, code 1 |
| Dump `pg_dumpall` | refus avant toute écriture | **OK**, code 1 |
| Base jetable après exécution | supprimée | **OK**, absente |

Contenu constaté sur la base restaurée : **105 tables**, **128 migrations**
dans `django_migrations`, `accounts_user` = 1, `members_member` = 5,
`core_site` = 1 — les lignes semées sont bien revenues.

Contrôles applicatifs sur la base restaurée :

```text
manage.py migrate --check  -> aucune migration en attente
manage.py check            -> System check identified no issues (0 silenced)
```

Chaîne de chiffrement : `backup_encrypt_upload.sh --dry-run` a chiffré le dump
réel et vérifié que le déchiffrement redonne un fichier **identique à
l'original** avant tout envoi.

### Ce qui n'a PAS été vérifié, et doit l'être sur le VPS

Ces points ne peuvent pas être prouvés hors de l'infrastructure réelle :

1. La planification Coolify elle-même (schedule, **Executions**, upload S3).
2. L'envoi `aws s3 cp` vers un vrai bucket, et la rétention distante.
3. Le chemin `--container` du script (exécution par `docker exec` dans la
   ressource PostgreSQL) : seul le chemin `--no-docker` a été exercé ici.
4. La restauration d'un volume de données réel : le test porte sur un jeu de
   semis, pas sur la base de production.
5. La version majeure de PostgreSQL en production : le test tourne en 18.1. Un
   dump ne se restaure pas vers une version majeure antérieure — vérifier la
   version réelle avant de s'y fier (§ 7.3, étape 3).

**La CI GitHub Actions du dépôt ne démarre pas** (jobs annotés « the job was
not started because your account is locked due to a billing issue »). Aucune
vérification automatique n'a tourné sur ces changements : tout ce qui est
rapporté ici a été exécuté en local.

Refaire ce test sur le VPS et compléter ce tableau avant de cocher la
restauration dans `PRODUCTION_CHECKLIST_COOLIFY.md`.

---

## 9. Risques résiduels

1. **La copie S3 de Coolify est en clair.** Désactiver **Enable S3** dans
   Coolify une fois les deux copies chiffrées vérifiées pendant une semaine :
   elles la remplacent.
2. **La passphrase vit sur le VPS.** Une compromission root donne accès aux
   sauvegardes chiffrées (§ 6). L'Object Lock empêche en revanche leur
   **destruction**, même avec les clés.
3. **Les scripts ne sont prouvés qu'en simulation** (faux client `aws`, faux
   `docker`) : envoi, verrou et rotation doivent être constatés sur le VPS
   réel, puis la case cochée dans la checklist.
4. **Le nom des conteneurs Coolify peut changer** lors d'une recréation de
   ressource : la sonde le révèle (échec du script), mais il faut mettre à jour
   `/etc/eebc-backup.env`.
5. **Celery Beat reste interdit** : seule la partie sauvegarde du schedule
   historique a été revue (§ 1).

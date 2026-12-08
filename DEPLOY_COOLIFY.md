# Déploiement EEBC — netcup + Coolify

Dernière mise à jour : 6 décembre 2026
Branche suivie : `develop`
Révision de recette : noter le SHA du commit déployé avant chaque validation

## 0. Serveur netcup et installation de Coolify

### Machine cible

| Élément | Valeur |
|---|---|
| Fournisseur | netcup (VPS) |
| Architecture | **ARM64 / aarch64** |
| CPU / RAM | 4 vCPU / 8 GiB |
| Disque | 128 GiB |
| IPv4 / IPv6 | voir la fiche netcup — ne pas écrire l'IP d'origine dans Git |

L'adresse IPv4 est l'origine réelle derrière Cloudflare. Elle se conserve dans Coolify
et dans le gestionnaire de secrets, pas dans le dépôt : un dépôt qui publie l'IP
d'origine annule la protection apportée par le proxy Cloudflare.

### Conséquences de l'architecture ARM64

Coolify construit l'image sur le serveur lui-même : la construction est native
aarch64, sans émulation QEMU et sans `--platform` à forcer dans le Compose.

Les briques natives du projet publient toutes des wheels `manylinux` aarch64
(`psycopg2-binary`, `numpy`, `pandas`, `Pillow`, `lxml`, `cryptography`, `nh3`,
`cffi`), et `python:3.13.15-slim-bookworm` ainsi que les paquets système
WeasyPrint existent en arm64. Aucune compilation depuis les sources n'est
attendue.

Avant d'ajouter une dépendance Python, vérifier qu'elle publie une wheel
aarch64 : à défaut, la construction compile depuis les sources sur le VPS, ou
échoue faute de chaîne de compilation dans l'image.

### Préparation du serveur

```bash
apt-get update && apt-get upgrade -y
timedatectl set-timezone America/Cayenne   # évite l'ajustement UTC de la section 12
curl -fsSL https://cdn.coollabs.io/coolify/install.sh | bash
```

Le pare-feu netcup affiché dans le panneau ne contient aucune règle tant
qu'aucune politique n'est créée : le filtrage réel est alors celui du système.
Ouvrir strictement 22, 80 et 443, et ne pas exposer publiquement le port 8000 de
l'interface Coolify.

```bash
ufw allow 22/tcp && ufw allow 80/tcp && ufw allow 443/tcp && ufw enable
```

### Pare-feu des ports publiés par Docker

`ufw` ne suffit pas. Docker écrit ses propres règles et court-circuite la chaîne
`INPUT` que filtre `ufw` : un port publié par un conteneur reste joignable depuis
Internet même quand `ufw` affiche `deny incoming`. `DOCKER-USER` est la seule
chaîne que Docker ne réécrit pas au démarrage d'un conteneur.

Le filtrage doit porter sur `--ctorigdstport`, le port **avant** traduction
d'adresse. Dans `DOCKER-USER` le paquet est déjà DNATé vers le port interne du
conteneur : `--dport 8000` n'y désignerait rien, puisque l'interface Coolify
écoute sur 8080 à l'intérieur du conteneur.

Le script `/usr/local/sbin/eebc-docker-firewall.sh`, lancé par l'unité
`eebc-docker-firewall.service` (`After=docker.service`, rejouée à chaque
redémarrage de Docker), applique deux volets :

| Ports | Règle |
| --- | --- |
| 8000, 6001, 6002, 8080 | fermés à Internet ; accès par tunnel SSH |
| 80/tcp, 443/tcp, 443/udp | ouverts aux **seules** plages publiées par Cloudflare |

Le `443/udp` compte : Traefik publie HTTP/3, et un filtrage limité à TCP
laisserait le contournement ouvert en QUIC.

Le script récupère les plages sur `cloudflare.com/ips-v4` et `ips-v6`, met le
résultat en cache dans `/var/lib/eebc/`, et retombe sur une liste embarquée si
le téléchargement échoue — au démarrage, avant que le réseau soit prêt. Les
réseaux internes (`127.0.0.0/8`, `10.0.0.0/8`, `172.16.0.0/12`) restent
autorisés, sans quoi les healthchecks d'un conteneur appelant le site par l'IP
du VPS seraient rejetés.

Vérifier :

```bash
curl -sS -o /dev/null -w '%{http_code}
' https://eglise-ebc.org/healthz/ping/   # 200
curl -sS --max-time 8 --resolve eglise-ebc.org:443:<IP_SERVEUR>      https://eglise-ebc.org/healthz/ping/                                        # doit expirer
```

Le port 22 n'est pas concerné : il est filtré par `ufw` dans la chaîne `INPUT`,
donc aucun risque de perdre l'accès SSH en appliquant ce script.

> **Avant de repasser le DNS en « DNS only » (nuage gris), lancer
> `eebc-docker-firewall.sh off`.** Sinon le challenge HTTP-01 de Let's Encrypt,
> qui arriverait alors en direct et non plus via Cloudflare, serait rejeté et le
> renouvellement du certificat échouerait.

### Vérification avant d'aller plus loin

Tant que le proxy Coolify n'écoute pas, Cloudflare renvoie **522** sur
`eglise-ebc.org` : l'edge est joignable mais l'origine ne répond pas. Vérifier
depuis un poste externe :

```bash
curl -I http://<IP_SERVEUR>/        # doit répondre (404 Traefik accepté)
```

Ne basculer le DNS qu'après la section 14, pas avant.

## 1. Architecture cible

La production est composée de ressources indépendantes :

- application Git Coolify basée sur `docker-compose.coolify.yml` ;
- service `web` Django/Gunicorn ;
- service `worker` Celery ;
- service one-shot `migrate` exécuté avant `web` et `worker` ;
- PostgreSQL géré comme ressource Database Coolify ;
- Redis géré comme ressource séparée Coolify ;
- médias sur Cloudinary ou stockage S3 compatible ;
- tâche planifiée Coolify pour `run_notifications` ;
- sauvegardes PostgreSQL Coolify avec copie S3 hors serveur.

PostgreSQL et Redis ne sont volontairement pas inclus dans le Compose applicatif : un redéploiement du code ne doit pas recréer ou coupler le cycle de vie des données au cycle de vie de l'application.

## 2. Fichiers de référence

- `Dockerfile` : image Python 3.13.15 + dépendances système WeasyPrint ;
- `docker-compose.coolify.yml` : web, worker et migration ;
- `gestion_eebc/settings/prod.py` : invariants de production ;
- `start.sh` : préflight Django puis Gunicorn ;
- `migrate.sh` : préflight du service one-shot `migrate` puis migrations ;
- `.env.example` : catalogue des variables ;
- `/healthz/ping/` : liveness sans dépendance externe.

La migration est terminée et les ressources Render ont été supprimées le 1er septembre 2026. `render.yaml` ne décrit donc plus rien d'accessible et n'est plus une source de vérité ; il peut être retiré du dépôt, son historique restant consultable dans Git.

Il n'existe plus de plateforme de repli : les sauvegardes PostgreSQL de la section 13 sont désormais le seul filet de sécurité de la production.

## 3. Créer PostgreSQL dans Coolify

Créer une ressource PostgreSQL dédiée dans le même projet/environnement Coolify.

Choisir une version **au moins égale** à celle de la base à reprendre : un dump ne se restaure jamais vers une version majeure antérieure. La migration de septembre 2026 a été faite en 18.6 des deux côtés.

Après démarrage :

1. vérifier que la base est `healthy` ;
2. récupérer l'URL interne PostgreSQL ;
3. l'enregistrer dans l'application sous `DATABASE_URL` ;
4. ne pas exposer PostgreSQL publiquement sauf besoin d'administration explicitement contrôlé.

Exemple de forme attendue :

```text
postgresql://USER:PASSWORD@HOST_INTERNE:5432/eebc
```

## 4. Créer Redis dans Coolify

Créer une ressource Redis dédiée, privée, dans le même environnement.

Renseigner son URL interne dans :

```text
REDIS_URL
```

Le Compose réutilise automatiquement cette URL comme broker et backend Celery.

## 5. Réseau entre ressources Coolify

Une application Docker Compose et des ressources PostgreSQL/Redis créées séparément ne partagent pas automatiquement le même réseau applicatif.

Activer **Connect to Predefined Network** des deux côtés : sur la stack applicative *et* sur les ressources PostgreSQL et Redis. Une ressource base de données Coolify reste sinon isolée sur son propre réseau, et le nom d'hôte interne ne se résout pas depuis les conteneurs de l'application. Utiliser ensuite les noms/URLs internes complets fournis par Coolify pour PostgreSQL et Redis.

Ne pas résoudre ce problème en exposant PostgreSQL ou Redis publiquement.

## 6. Créer l'application Git

Dans Coolify :

1. créer une nouvelle ressource depuis le dépôt GitHub `beaudelaire1/gestion-eebc` ;
2. sélectionner la branche `develop` et noter le SHA exact utilisé pour la recette ;
3. choisir le build pack `Docker Compose` ;
4. définir `docker-compose.coolify.yml` comme emplacement du Compose ;
5. activer **Connect to Predefined Network** ;
6. charger la définition ;
7. vérifier que Coolify détecte `migrate`, `web` et `worker` ;
8. rendre public uniquement le service `web`.

Le service public écoute en interne sur le port `8000`. Selon la version de Coolify, le champ Domains attend soit `https://eglise-ebc.org:8000`, soit le seul domaine — le gestionnaire de domaines récent déduit le port depuis le `expose` du Compose. Vérifier dans les deux cas que le routeur généré fonctionne (voir l'annexe).

Saisir les domaines à la main : un copier-coller depuis un client qui transforme les URL en liens injecte du markdown dans la règle Traefik.

## 7. Variables obligatoires

Minimum de démarrage :

```text
SECRET_KEY=<secret stable >= 32 caractères>
ALLOWED_HOSTS=eglise-ebc.org,www.eglise-ebc.org
CSRF_TRUSTED_ORIGINS=https://eglise-ebc.org,https://www.eglise-ebc.org
DATABASE_URL=<URL PostgreSQL interne Coolify>
REDIS_URL=<URL Redis interne Coolify>
TRUSTED_PROXY_IPS=<CIDR réel du réseau/proxy Traefik>
MEDIA_STORAGE_BACKEND=cloudinary
CLOUDINARY_URL=cloudinary://API_KEY:API_SECRET@CLOUD_NAME
SITE_URL=https://eglise-ebc.org
SITE_NAME=EEBC
```

La configuration média fait partie du minimum de démarrage : `settings.prod` la valide à
l'import, donc une variable média absente fait échouer `migrate`, `web` et `worker` avant
toute connexion à PostgreSQL. Voir la section 8 pour l'alternative S3.

Ne jamais utiliser :

```text
TRUSTED_PROXY_IPS=0.0.0.0/0
TRUSTED_PROXY_IPS=::/0
```

Pour identifier le subnet réellement utilisé par le proxy Docker/Coolify, inspecter les réseaux Docker du serveur netcup puis renseigner uniquement le réseau nécessaire. Ne pas recopier un CIDR d'exemple sans le vérifier sur le serveur.

`GUNICORN_FORWARDED_ALLOW_IPS=*` est acceptable dans cette architecture parce que le port 8000 n'est pas publié sur l'hôte : Gunicorn n'est accessible que depuis le réseau Docker/proxy. La confiance dans l'adresse IP cliente reste, elle, contrôlée séparément par `TRUSTED_PROXY_IPS` dans Django.

## 8. Stockage média

### Option A — conserver Cloudinary

```text
MEDIA_STORAGE_BACKEND=cloudinary
CLOUDINARY_URL=cloudinary://API_KEY:API_SECRET@CLOUD_NAME
```

Cette option minimise le changement pendant la migration d'hébergeur.

### Option B — stockage S3 compatible

```text
MEDIA_STORAGE_BACKEND=s3
AWS_ACCESS_KEY_ID=...
AWS_SECRET_ACCESS_KEY=...
AWS_STORAGE_BUCKET_NAME=...
AWS_S3_ENDPOINT_URL=https://...
AWS_S3_REGION_NAME=...
AWS_S3_ADDRESSING_STYLE=path
AWS_LOCATION=media
```

`AWS_S3_CUSTOM_DOMAIN` est facultatif.

Le backend S3 utilise des URLs signées par défaut et n'écrase pas un fichier existant portant le même nom.

Avant de basculer de Cloudinary vers S3, migrer les médias existants et vérifier les URLs utilisées par les documents déjà enregistrés. Ne pas changer simplement la variable de backend si des fichiers historiques existent uniquement sur Cloudinary.

## 9. Email et intégrations

Configurer au minimum si l'envoi email est utilisé :

```text
EMAIL_BACKEND=hostinger
HOSTINGER_EMAIL_HOST=smtp.hostinger.com
HOSTINGER_EMAIL_PORT=587
HOSTINGER_EMAIL_USE_TLS=True
HOSTINGER_EMAIL_HOST_USER=...
HOSTINGER_EMAIL_HOST_PASSWORD=...
DEFAULT_FROM_EMAIL=EEBC <contact@eglise-ebc.org>
```

Ajouter ensuite les secrets Stripe, Meta WhatsApp, Turnstile et Sentry uniquement pour les fonctions réellement activées.

## 10. Migrations

À chaque déploiement, le service one-shot `migrate` exécute `migrate.sh` :

1. contrôle des variables obligatoires, y compris la configuration média ;
2. attente bornée de PostgreSQL (`MIGRATE_DB_WAIT_SECONDS`, 90 s par défaut) ;
3. contrôle d'accès à Redis ;
4. `python manage.py migrate --noinput` ;
5. `python manage.py migrate --check` ;
6. `python manage.py setup_sites`, **uniquement si aucun `Site` n'existe**.

Le seed est conditionnel parce qu'il force adresse, téléphone, email et horaires avec des valeurs codées en dur : le rejouer sur une base peuplée effacerait toute modification faite depuis l'admin.

`web` et `worker` ne démarrent que si `migrate` termine avec succès.

Les migrations ne sont jamais exécutées pendant la construction de l'image Docker.

### Diagnostiquer un échec de `migrate`

Coolify lance `docker compose up -d` : le journal de déploiement n'affiche que
`service "migrate" didn't complete successfully: exit 1`, jamais la sortie du conteneur.
La cause réelle est dans les logs du conteneur, qui reste présent après l'échec :

```bash
docker logs "$(docker ps -a --filter name=migrate- --format '{{.Names}}' | head -n1)"
```

`migrate.sh` y écrit une ligne `ERREUR MIGRATION EEBC:` nommant la variable manquante ou
la dépendance injoignable.

## 11. Fichiers statiques et PDF

Le `Dockerfile` :

1. installe `requirements/prod.txt` ;
2. exécute `pip check` ;
3. installe les bibliothèques système Pango/Harfbuzz nécessaires à WeasyPrint ;
4. génère un PDF de contrôle ;
5. exécute le contrôle Django avec `settings.build` ;
6. exécute `collectstatic` avec `settings.build`.

Une erreur WeasyPrint ou `collectstatic` doit donc faire échouer le build.

## 12. Tâche quotidienne de notifications

Ne pas lancer Celery Beat pendant la première migration : le fichier `gestion_eebc/celery.py` contient d'autres tâches historiques, dont des tâches de backup local qui n'ont pas encore été validées pour la nouvelle infrastructure.

Créer dans Coolify une Scheduled Task ciblant le conteneur `web` :

```text
Commande : python manage.py run_notifications --all
```

Le serveur netcup a été réglé sur `America/Cayenne` à l'installation : la planification
correcte est donc `0 7 * * *`, et non la variante UTC ci-dessous. Celle-ci n'est conservée
que pour un serveur reconstruit sans ce réglage.

Si le serveur netcup/Coolify reste en UTC :

```text
0 10 * * *
```

correspond à 07:00 en Guyane.

Si le serveur est explicitement configuré en `America/Cayenne`, utiliser :

```text
0 7 * * *
```

Vérifier le timezone réel du serveur avant d'enregistrer la tâche, puis utiliser `Execute Now` une première fois pour vérifier la commande.

## 13. Sauvegardes PostgreSQL

**Procédure complète : [docs/SAUVEGARDE_RESTAURATION.md](docs/SAUVEGARDE_RESTAURATION.md).**
Cette section n'en garde que les décisions.

Utiliser les sauvegardes moteur PostgreSQL de Coolify, pas une archive du volume Docker et pas la commande historique `backup_db` comme unique sauvegarde.

Configuration retenue :

- dump PostgreSQL quotidien planifié sur la ressource PostgreSQL ;
- **Specific databases** → `postgres` : la base applicative porte ce nom (§ 15), et un dump de base unique est au format `custom`, donc restaurable dans une base jetable ;
- rétention locale courte (7 jours, plafond 5 Go) ;
- copie vers un stockage S3 compatible hors du VPS ;
- rétention distante supérieure à la rétention locale (30 jours côté Coolify, 90 jours pour la copie chiffrée) ;
- copie chiffrée hors site par `deploy/backup_encrypt_upload.sh` en cron root : **les sauvegardes Coolify ne sont pas chiffrées côté client**, et la base contient des données de mineurs ;
- test de restauration dans une base jetable par `deploy/restore_postgres_check.sh` avant validation de production.

Ne pas vérifier une sauvegarde avec « Import backup » de Coolify : l'import restaure dans la base ouverte et peut écraser les données. La vérification passe par `deploy/restore_postgres_check.sh`, qui restaure dans une base jetable puis la supprime.

Les tâches de sauvegarde historiques ont été retirées du schedule Celery : elles écrivaient dans le conteneur applicatif, qui n'a pas de volume, et `pg_dump` est absent de l'image. Voir le commentaire dans `gestion_eebc/celery.py`.

Une sauvegarde réussie sans test de restauration ne constitue pas une preuve de récupérabilité.

## 14. Vérifications avant bascule DNS

Le déploiement de recette doit valider au minimum :

```text
/healthz/ping/            -> 200
/healthz/lite/            -> DB + Redis sains
```

Puis vérifier :

- page publique ;
- login/logout ;
- session sur plusieurs requêtes ;
- permissions et 2FA ;
- lecture/écriture PostgreSQL ;
- Redis/rate limiting ;
- upload puis relecture d'un média ;
- génération PDF réelle ;
- envoi email réel ;
- exécution d'une tâche Celery ;
- `run_notifications --all` via Scheduled Task ;
- Stripe/Meta uniquement si les intégrations sont activées ;
- redémarrage du web sans perte de données ;
- sauvegarde PostgreSQL puis restauration isolée.

## 15. Reprise des données depuis l'ancien hébergeur

### Repérer les noms réels

Coolify nomme le conteneur d'une ressource base de données d'après son **UUID**, pas d'après
« postgres ». La base applicative elle-même porte le nom `postgres`, base de maintenance par
défaut de l'image. Relever les noms avant toute commande :

```bash
docker ps -a --format '{{.Names}} {{.Status}}'
```

### Vérifier les versions

Un dump ne se restaure jamais vers une version majeure antérieure. Comparer source et cible
avant de commencer :

```bash
docker exec <CONTENEUR_PG> sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "SHOW server_version"'
```

Si la source est plus récente que la cible, recréer la ressource PostgreSQL Coolify dans la
bonne version — opération indolore tant que la base cible ne contient que des données de seed,
impossible une fois les données réelles importées.

### Suspendre les écritures à la source

Avant la copie finale, suspendre le service web **et les tâches planifiées** de l'ancien
hébergeur. Un cron de notifications resté actif continue d'écrire dans la base et d'envoyer des
messages aux membres.

### Dump

Lancer `pg_dump` depuis le conteneur PostgreSQL de destination, pour que la version du client
corresponde à celle du serveur cible :

```bash
docker exec <CONTENEUR_PG> pg_dump --no-owner --no-privileges -Fc "<URL_EXTERNE_SOURCE>?sslmode=require" > /root/source.dump
```

Contrôler le contenu, pas seulement la taille du fichier :

```bash
docker exec -i <CONTENEUR_PG> pg_restore --list < /root/source.dump | grep -c "TABLE DATA"
```

### Restauration

Sauvegarder d'abord la base actuelle :

```bash
docker exec <CONTENEUR_PG> sh -c 'pg_dump --no-owner --no-privileges -Fc -U "$POSTGRES_USER" "$POSTGRES_DB"' > /root/avant_restore.dump
```

Arrêter l'application pour qu'aucune connexion ne se rouvre pendant la bascule :

```bash
docker stop <CONTENEUR_WEB> <CONTENEUR_WORKER>
```

Vider le schéma. Ne pas tenter `DROP DATABASE` : la base applicative s'appelant `postgres`, elle
est ouverte par la connexion courante et le serveur refuse.

```bash
docker exec <CONTENEUR_PG> sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "DROP SCHEMA public CASCADE" -c "CREATE SCHEMA public" -c "GRANT ALL ON SCHEMA public TO \"$POSTGRES_USER\"" -c "GRANT ALL ON SCHEMA public TO public"'
```

Restaurer :

```bash
docker exec -i <CONTENEUR_PG> sh -c 'pg_restore --no-owner --no-privileges -U "$POSTGRES_USER" -d "$POSTGRES_DB"' < /root/source.dump
```

Redéployer ensuite depuis Coolify plutôt que de relancer les conteneurs à la main : le service
`migrate` doit rejouer son préflight sur la base restaurée.

### Vérifier

```bash
docker exec <CONTENEUR_WEB> python manage.py shell -c "from apps.members.models import Member; print(Member.objects.count())"
```

Trois points à connaître :

- **les sessions restaurées sont invalides** : elles sont signées avec le `SECRET_KEY` de
  l'ancien environnement. Les empreintes de mots de passe, elles, restent valides ;
- **les médias suivent sans action** tant que `CLOUDINARY_URL` et `MEDIA_STORAGE_BACKEND` sont
  inchangés : la base ne stocke que des chemins ;
- **les fichiers `.dump` contiennent des données personnelles.** Les sortir du serveur ou les
  supprimer une fois la vérification faite.

## 16. Bascule DNS derrière Cloudflare

Le domaine `eglise-ebc.org` est géré par Cloudflare. La bascule se fait donc dans le DNS
Cloudflare, pas chez le registrar, et deux réglages Cloudflare peuvent casser le site.

### Valider l'origine avant de toucher au DNS

Forcer la résolution vers le VPS sans rien changer publiquement :

```bash
curl -k --resolve eglise-ebc.org:443:<IP_DU_VPS> https://eglise-ebc.org/healthz/ping/
```

Le `-k` est attendu : tant que le DNS public ne pointe pas sur le serveur, Let's Encrypt ne peut
pas valider le challenge HTTP et Traefik sert un certificat auto-signé. Une réponse `200` prouve
que le routage Traefik et l'application sont corrects.

### Basculer

1. enregistrement `A` de l'apex et du `www` → IP du VPS ;
2. statut proxy sur **DNS only** (nuage gris) le temps de l'émission du certificat : le proxy
   orange fait échouer le challenge HTTP-01 ;
3. **traiter explicitement l'IPv6.** Le VPS netcup dispose d'un préfixe IPv6, mais un
   enregistrement `AAAA` hérité de l'ancien hébergeur enverrait les visiteurs IPv6 au mauvais
   endroit, avec un site qui fonctionne pour les uns et pas pour les autres. Deux choix
   seulement : supprimer tout `AAAA`, ou le pointer vers l'IPv6 du VPS après avoir vérifié que
   le proxy Coolify écoute bien en IPv6 (`ss -ltnp | grep ':443'`). Ne pas laisser d'`AAAA`
   non vérifié ;
4. vérifier la propagation :

```bash
dig +short eglise-ebc.org @1.1.1.1
```

5. déclencher l'émission du certificat, Traefik ne réessayant pas immédiatement après un échec :

```bash
docker restart coolify-proxy
```

6. vérifier le certificat réel, sans `-k` :

```bash
echo | openssl s_client -connect eglise-ebc.org:443 -servername eglise-ebc.org 2>/dev/null | openssl x509 -noout -issuer -dates
```

### Remettre le proxy Cloudflare

Passer SSL/TLS en **Full (strict)** *avant* de remettre le nuage orange.

Le mode `Flexible` provoquerait une boucle de redirection infinie : Cloudflare parlerait en HTTP
à l'origine, Django verrait `X-Forwarded-Proto: http` et renverrait une redirection vers HTTPS,
indéfiniment.

Une fois le proxy rétabli, l'IP cliente doit venir de `CF-Connecting-IP` : avec
`TRUSTED_PROXY_IPS` seul, Django remonte `X-Forwarded-For` d'un cran et obtient l'IP du nœud
Cloudflare, pas celle du visiteur. Le rate limiting compte alors tous les visiteurs ensemble et
les journaux d'audit attribuent toutes les actions aux mêmes adresses.

`docker-compose.coolify.yml` pose donc `TRUSTED_CLIENT_IP_HEADER=HTTP_CF_CONNECTING_IP` par
défaut. Cet en-tête n'est digne de confiance **que** parce que l'origine n'est pas joignable en
direct : le filtrage de 80 et 443 sur les plages Cloudflare est décrit en section 0 et n'est pas
optionnel. Sans lui, n'importe qui atteint l'IP du VPS, se déclare l'adresse qu'il veut et
contourne le rate limiting.

`TRUSTED_PROXY_IPS` reste requis : il sert de repli quand l'en-tête est absent, par exemple pour
un appel interne au réseau Docker. Un en-tête absent ou invalide retombe sur `REMOTE_ADDR`, donc
la configuration ne casse rien si Cloudflare est retiré.

### Validation navigateur

Elle n'est possible qu'après l'obtention du certificat. `SECURE_HSTS_SECONDS` valant un an avec
`preload`, les navigateurs ayant déjà visité le site refusent toute exception de certificat, y
compris via le fichier `hosts`. Avant la bascule, seuls les contrôles `curl` sont exploitables.

## 17. Démantèlement de l'ancien hébergeur

Une fois la recette validée et la fenêtre de rollback écoulée :

1. supprimer les services applicatifs ;
2. supprimer **les tâches planifiées** en priorité : un cron de notifications resté actif
   enverrait des messages en double aux membres ;
3. régénérer le mot de passe de la base source ;
4. conserver un dump hors ligne avant suppression définitive de la base.

## 18. Critère de validation

netcup + Coolify est déclaré prêt uniquement lorsque :

1. l'image Docker se construit ;
2. `migrate` réussit ;
3. `web` reste healthy ;
4. le worker Celery reste actif ;
5. les parcours critiques sont vérifiés ;
6. le stockage média persiste ;
7. une sauvegarde PostgreSQL est créée et restaurée avec succès ;
8. la tâche quotidienne est exécutée au bon fuseau ;
9. le déploiement depuis GitHub fonctionne après un nouveau commit.

## Annexe — diagnostics

### `service "migrate" didn't complete successfully: exit 1`

Coolify lance `docker compose up -d` : la sortie du conteneur `migrate` n'apparaît jamais dans le
journal de déploiement. Le conteneur, lui, reste présent après l'échec :

```bash
docker logs "$(docker ps -a --filter name=migrate- --format '{{.Names}}' | head -n1)"
```

`migrate.sh` y écrit une ligne `ERREUR MIGRATION EEBC:` nommant la variable manquante ou la
dépendance injoignable. Au-delà, c'est une traceback Django.

### `no available server`

Réponse du routeur attrape-tout de Coolify : aucun routeur Traefik ne correspond au domaine
demandé. Vérifier les règles réellement générées :

```bash
docker inspect -f '{{range $k,$v := .Config.Labels}}{{$k}}={{$v}}{{"\n"}}{{end}}' <CONTENEUR_WEB> | grep -i rule
```

Les labels Traefik sont figés à la **création** du conteneur : après modification des domaines,
un redéploiement est nécessaire, un simple enregistrement ne suffit pas.

Saisir les domaines **à la main** dans l'interface. Un copier-coller depuis un client qui
transforme les URL en liens injecte du markdown dans la règle, et le routeur ne correspond alors
à rien.

### `503` sur toutes les URL

Les conteneurs sont en cours de recréation, ou `migrate` a échoué : avec
`depends_on: service_completed_successfully`, `web` et `worker` ne sont jamais créés si la
migration échoue.

```bash
docker ps -a --format '{{.Names}} {{.Status}}'
```

### `400 Bad Request` sur une sonde locale

Django rejette tout `Host` absent de `ALLOWED_HOSTS`. Une sonde qui appelle `127.0.0.1` doit se
présenter avec un hôte autorisé, sinon le healthcheck reste `unhealthy` en permanence — et
Traefik écarte les conteneurs qui ne sont pas `healthy`.

### `500` sur toutes les pages, santé à `200`

`CompressedManifestStaticFilesStorage` lève une `ValueError` au rendu pour tout fichier absent du
manifeste. Les endpoints de santé ne rendant aucun template, ils continuent de répondre `200`.
Le test `apps/core/test_static_template_references.py` vérifie ce cas hors production.

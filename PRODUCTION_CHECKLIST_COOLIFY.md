# Checklist pré-production — netcup + Coolify

Cette checklist exige des preuves observées sur l'environnement netcup/Coolify. Une configuration présente dans Git ne prouve pas qu'elle fonctionne en production.

## Build

- [ ] `Dockerfile` construit avec Python 3.13.15.
- [ ] `pip check` réussit dans le build.
- [ ] smoke test WeasyPrint réussit.
- [ ] `collectstatic` réussit avec `gestion_eebc.settings.build`.
- [ ] aucune migration n'est exécutée pendant le build.

## Configuration runtime

- [ ] `DJANGO_SETTINGS_MODULE=gestion_eebc.settings.prod`.
- [ ] `SECRET_KEY` stable et non triviale.
- [ ] `ALLOWED_HOSTS` limité aux domaines réellement servis.
- [ ] `CSRF_TRUSTED_ORIGINS` correspond aux domaines HTTPS.
- [ ] `DEBUG=False`.
- [ ] cookies session/CSRF sécurisés.
- [ ] HTTPS et HSTS vérifiés.

## Proxy Coolify / Traefik

- [ ] le service web n'a aucun port publié directement sur l'hôte.
- [ ] le domaine Coolify cible le port interne `8000`.
- [ ] `X-Forwarded-Proto` est correctement reçu par Django.
- [ ] `TRUSTED_PROXY_IPS` contient uniquement le subnet réellement utilisé par le proxy.
- [ ] aucun `0.0.0.0/0` ou `::/0` n'est configuré.
- [ ] l'IP cliente observée par le rate limiting correspond au client et non à Traefik.
- [ ] `TRUSTED_CLIENT_IP_HEADER=HTTP_CF_CONNECTING_IP` derrière Cloudflare, et l'IP
      journalisée est bien celle du visiteur, pas celle d'un nœud Cloudflare.

## Exposition réseau

`ufw` ne protège pas les ports publiés par Docker : Docker écrit ses propres règles et
court-circuite la chaîne `INPUT`. Les preuves ci-dessous doivent être obtenues **depuis un
poste externe**, pas depuis le VPS.

- [ ] `eebc-docker-firewall.service` est `enabled` et `active`.
- [ ] 8000, 6001, 6002 et 8080 ne répondent pas depuis Internet.
- [ ] 80/tcp, 443/tcp **et 443/udp** sont restreints aux plages publiées par Cloudflare
      (le `443/udp` compte : Traefik publie HTTP/3).
- [ ] l'origine ne répond plus en direct : `curl --resolve eglise-ebc.org:443:<IP> …` expire.
- [ ] le site répond toujours `200` via Cloudflare après application du filtrage.
- [ ] les règles survivent à un `systemctl restart docker` puis à un redémarrage du VPS.

## PostgreSQL

- [ ] PostgreSQL est une ressource Coolify distincte et privée.
- [ ] l'application utilise l'URL interne via `DATABASE_URL`.
- [ ] **Connect to Predefined Network** est activé si nécessaire pour joindre la base.
- [ ] le service `migrate` réussit.
- [ ] `python manage.py migrate --check` ne signale rien.
- [ ] lecture/écriture applicative vérifiée.

## Redis / Celery

- [ ] Redis est une ressource privée distincte.
- [ ] `REDIS_URL` utilise l'URL interne.
- [ ] Django cache et Celery partagent le Redis attendu.
- [ ] le worker Celery reste actif après redéploiement.
- [ ] une tâche Celery réelle est exécutée.
- [ ] rate limiting cohérent entre plusieurs workers/requêtes.

## Médias

- [ ] `MEDIA_STORAGE_BACKEND` vaut explicitement `cloudinary` ou `s3`.
- [ ] si Cloudinary : `CLOUDINARY_URL` est valide.
- [ ] si S3 : endpoint, région, bucket et credentials sont valides.
- [ ] upload puis relecture d'un média réussis.
- [ ] média encore accessible après redéploiement du web.
- [ ] migration des médias historiques validée avant changement de provider.

## Santé et disponibilité

- [ ] `/healthz/ping/` répond 200.
- [ ] `/healthz/lite/` valide PostgreSQL + Redis.
- [ ] le conteneur web reste `healthy`.
- [ ] aucune boucle de restart Gunicorn/worker.
- [ ] les 5xx sont visibles dans les logs et/ou Sentry.

## Email et notifications

- [ ] connexion Hostinger SMTP 587 réussie depuis le VPS.
- [ ] email de test réellement reçu.
- [ ] Scheduled Task Coolify `python manage.py run_notifications --all` créée.
- [ ] fuseau du serveur vérifié avant choix de l'expression cron.
- [ ] `Execute Now` réussit.
- [ ] résultat métier de la tâche vérifié.

## Sauvegardes

Procédure : [docs/SAUVEGARDE_RESTAURATION.md](docs/SAUVEGARDE_RESTAURATION.md).

- [ ] sauvegarde PostgreSQL moteur configurée dans Coolify.
- [ ] `Specific databases` renseigné avec le nom réel de la base applicative
      (`postgres`), vérifié par `psql -lAt` et non supposé.
- [ ] copie S3 hors serveur activée.
- [ ] rétention locale définie.
- [ ] rétention distante définie, supérieure à la locale.
- [ ] Backup Now crée un fichier non vide.
- [ ] copie chiffrée hors site planifiée (`deploy/backup_encrypt_upload.sh`), et
      son code de retour surveillé.
- [ ] passphrase de chiffrement conservée hors du VPS et hors du bucket, accès
      vérifié par une deuxième personne.
- [ ] restauration testée dans une base jetable
      (`deploy/restore_postgres_check.sh`), pas avec `Import backup`.
- [ ] application testée contre la base restaurée (`migrate --check` + `check`).
- [ ] date du dernier test de restauration notée dans
      `docs/SAUVEGARDE_RESTAURATION.md` § 8.
- [ ] **règle 3-2-1** : seconde destination S3 chez un autre fournisseur que
      netcup et que la première, avec ses propres clés
      (`BACKUP_S3_SECONDARY_*`), et premier envoi constaté dans les deux buckets.
- [ ] **immuabilité** : Object Lock actif sur le bucket B2
      (`BACKUP_S3_LOCK=object`, `BACKUP_OBJECT_LOCK_DAYS` renseigné), règle de
      rétention 30 j sur le bucket R2 (`BACKUP_S3_SECONDARY_LOCK=bucket`),
      tentative de suppression d'un objet refusée sur les deux (preuve notée).
- [ ] dump Coolify **horaire** et copie hors site horaire (RPO 1 h).
- [ ] **médias** : `deploy/backup_media.sh` planifié chaque nuit, manifeste sans
      fichier introuvable.
- [ ] **sondes** base, médias et restauration créées, alertes reçues par le
      prestataire **et** un référent de l'église (test : couper un cron).
- [ ] **contrôle mensuel** `deploy/verify_offsite_backup.sh` planifié et exécuté
      une première fois à la main avec succès.
- [ ] **exercice de reprise** chronométré (RTO 4 h) et noté au § 8.
- [ ] secrets de production exportés dans le coffre partagé avec l'église.
- [ ] snapshots netcup hebdomadaires activés (complément, pas substitut).

## Parcours critiques

- [ ] page publique.
- [ ] login/logout.
- [ ] changement de mot de passe.
- [ ] 2FA.
- [ ] permissions par rôles.
- [ ] données membres sensibles protégées.
- [ ] finance : parcours critique.
- [ ] génération PDF métier.
- [ ] création/lecture document ou média.
- [ ] webhook Stripe si activé.
- [ ] webhook Meta si activé.

## CI / livraison Git

- [ ] GitHub Actions obtient réellement un runner (`runner_id != 0`).
- [ ] les jobs contiennent des étapes exécutées.
- [ ] tests Python 3.11 exécutés.
- [ ] tests Python 3.13 exécutés.
- [ ] sécurité/lint exécutés.
- [ ] image Docker construite par CI.
- [ ] un nouveau commit GitHub déclenche bien un redéploiement Coolify.

## Bascule

- [ ] sauvegarde finale Render réalisée.
- [ ] fenêtre d'écriture maîtrisée pendant migration finale.
- [ ] PostgreSQL transféré et contrôlé.
- [ ] médias transférés si nécessaire.
- [ ] recette Coolify validée avant changement DNS.
- [ ] DNS basculé.
- [ ] SSL/TLS Cloudflare en **Full (strict)**, l'origine présentant un certificat Let's Encrypt
      valide — en « Full », Cloudflare accepte n'importe quel certificat côté origine, y compris
      un faux.
- [ ] sauvegarde PostgreSQL Coolify planifiée, copiée hors du VPS, et restauration testée.

## Verdict

Le déploiement netcup/Coolify n'est **VALIDÉ** que lorsque les preuves runtime ci-dessus sont obtenues. La présence du Dockerfile, du Compose ou d'une checklist ne suffit pas à déclarer la production prête.

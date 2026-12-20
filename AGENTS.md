# AGENTS.md

## Mission
Travailler dans ce dépôt EEBC avec des changements ciblés, vérifiables et compatibles avec les flux Django, HTMX et Flutter existants. Pour les audits, produire des constats sourcés, priorisés et actionnables avant toute proposition de refactor.

## Lire D'abord
- Vue d'ensemble : [README.md](README.md), [LIRE_DABORD.md](LIRE_DABORD.md), [ARCHITECTURE.md](ARCHITECTURE.md).
- Déploiement cible : [DEPLOY_COOLIFY.md](DEPLOY_COOLIFY.md), [PRODUCTION_CHECKLIST_COOLIFY.md](PRODUCTION_CHECKLIST_COOLIFY.md), [DEPLOYMENT_GUIDE.md](DEPLOYMENT_GUIDE.md), [Dockerfile](Dockerfile), [docker-compose.coolify.yml](docker-compose.coolify.yml).
- Sauvegarde et restauration PostgreSQL : [docs/SAUVEGARDE_RESTAURATION.md](docs/SAUVEGARDE_RESTAURATION.md).
- Il n'existe plus de plateforme de repli : Render puis OVH ont été abandonnés et leurs fichiers supprimés. Les sauvegardes (règle 3-2-1) sont le seul filet de sécurité.
- API et mobile : [docs/API_DOCUMENTATION.md](docs/API_DOCUMENTATION.md), [eebc_mobile/README.md](eebc_mobile/README.md), [eebc_mobile/docs/PUBLIC_FEATURES.md](eebc_mobile/docs/PUBLIC_FEATURES.md).
- Audit Atlas Prime : [.skill/AGENTS.md](.skill/AGENTS.md), [.skill/.gemini/context/audit-checklist.md](.skill/.gemini/context/audit-checklist.md), [.skill/.codex/skills/atlas-prime/references/security-checklist.md](.skill/.codex/skills/atlas-prime/references/security-checklist.md), [.skill/.codex/skills/atlas-prime/templates/audit-report.md](.skill/.codex/skills/atlas-prime/templates/audit-report.md).

## Architecture
- Backend : Django 5.2 LTS, Python 3.13, DRF/JWT, Celery/Redis, WeasyPrint, Stripe, Hostinger SMTP, stockage Cloudinary ou S3 compatible en production.
- Frontend web : templates Django, Bootstrap 5, HTMX et Alpine.js. Ne pas introduire React.
- Mobile : Flutter dans [eebc_mobile](eebc_mobile), avec Provider, GoRouter, Dio, JWT refresh sérialisé, cache local SharedPreferences.
- Configuration Django : [gestion_eebc/settings/base.py](gestion_eebc/settings/base.py), `dev.py`, `test.py`, `build.py`, `prod.py`. Les tests utilisent [gestion_eebc/settings/test.py](gestion_eebc/settings/test.py).
- Production cible : image Docker unique réutilisée par le web et le worker ; PostgreSQL et Redis restent des ressources Coolify séparées afin de découpler le cycle de vie applicatif et le cycle de vie des données.
- Apps métier sous [apps](apps) : garder les responsabilités locales aux apps; éviter de déplacer du métier entre apps sans justification explicite.

## Commandes Utiles
- Installer le backend : `pip install -r requirements/dev.txt`.
- Lancer Django : `python manage.py runserver`.
- Tests backend : `pytest`, `pytest -m security`, `pytest --cov=apps`.
- Contrôle sécurité Django : `python manage.py check --deploy`.
- Build production : `docker build -t gestion-eebc .`.
- Qualité backend alignée CI : `flake8 apps --count --max-complexity=10 --max-line-length=127 --statistics`, `black --check apps gestion_eebc`, `isort --check-only apps gestion_eebc`.
- Audit sécurité CI : `bandit -r apps gestion_eebc --skip B101,B601,B607`, `safety check`, `pip-audit`, Semgrep via workflow.
- Mobile depuis [eebc_mobile](eebc_mobile) : `flutter pub get`, `flutter analyze`, `flutter test`, `flutter run -d android`.

## Conventions De Travail
- Respecter le système de rôles custom (`User.role` CSV, décorateurs `@role_required`, mixins associés) au lieu d'introduire le modèle Django `Permission` sans migration planifiée.
- Toute modification métier doit vérifier permissions, validations de formulaires, impacts admin, logs d'audit et tests existants.
- Les changements touchant paiements, reçus, imports, uploads, API, données membres ou communications doivent être traités comme sensibles.
- Les tests partagés utilisent [conftest.py](conftest.py) et [test_factories.py](test_factories.py); réutiliser les fixtures et factories existantes.
- En test, Celery est eager, l'email est en mémoire et le stockage média est temporaire; cela ne prouve pas le comportement Redis, SMTP, Cloudinary/S3 ou Coolify.
- Les fichiers Firebase mobiles (`google-services.json`, `GoogleService-Info.plist`) ne sont pas dans le dépôt et ne doivent pas être ajoutés.
- Ne pas réintroduire une dépendance Render dans `settings.prod`, `start.sh` ou la configuration média.
- Ne pas livrer de bouton ou d'écran qui annonce une fonction non branchée (« à implémenter ») : retirer l'action tant qu'elle ne fait rien.
- Ne pas activer Celery Beat en production Coolify tant que l'ensemble du schedule historique n'a pas été revu. La partie sauvegarde est revue : les tâches de backup local ont été retirées du schedule et la sauvegarde de production passe par Coolify ([docs/SAUVEGARDE_RESTAURATION.md](docs/SAUVEGARDE_RESTAURATION.md)). Les autres tâches historiques (notifications, reçus fiscaux, nettoyage de logs) ne sont pas revues : l'interdiction reste valable pour elles.
- Ne pas remettre de sauvegarde de base pilotée par l'application (tâche Celery, commande planifiée) : elle écrit dans le conteneur applicatif, qui n'a pas de volume, et ne survit pas au redéploiement.

## Audit
- Commencer par définir le périmètre, les données sensibles, les acteurs/roles et les chemins d'entrée (`urls.py`, vues, formulaires, serializers, templates, tasks, webhooks).
- Vérifier au minimum : contrôle d'accès, validation d'entrées, CSRF/XSS/IDOR/path traversal, secrets et logs, uploads, intégrations externes, migrations, performance des requêtes et couverture de tests.
- Pour la finance, vérifier Stripe signature/idempotence, création de transactions, reçus PDF/email, montants, devises, exports et journalisation.
- Pour les documents/imports/uploads, vérifier taille/type de fichier, visibilité par rôle, chemins de stockage, Cloudinary/S3 et erreurs utilisateur.
- Pour l'API/mobile, vérifier JWT, refresh token, blacklist, rate limiting, endpoints publics et cohérence avec [docs/API_DOCUMENTATION.md](docs/API_DOCUMENTATION.md).
- Pour la production Coolify, vérifier en plus : build Docker réel, migration one-shot, healthchecks, réseau privé vers PostgreSQL/Redis, proxy Traefik, persistance média, sauvegarde PostgreSQL distante et restauration testée.
- Livrer les audits avec constats en premier, classés par gravité, puis validations faites, risques résiduels et prochaines corrections recommandées.

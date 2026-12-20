# Guide de déploiement EEBC

## Cible en cours : netcup + Coolify

La procédure de migration et de production cible est maintenant décrite dans :

- `DEPLOY_COOLIFY.md` : runbook netcup/Coolify ;
- `PRODUCTION_CHECKLIST_COOLIFY.md` : preuves exigées avant validation ;
- `Dockerfile` : image de production reproductible ;
- `docker-compose.coolify.yml` : services applicatifs Coolify ;
- `.python-version` : runtime Python ;
- `requirements/prod.txt` : dépendances Python ;
- `gestion_eebc/settings/prod.py` : invariants runtime ;
- `start.sh` : démarrage Gunicorn.

La branche suivie par Coolify est `develop`. Pour chaque recette, noter le SHA exact déployé afin que les preuves et un éventuel rollback restent reproductibles.

## Historique

La production a été migrée de Render vers OVH + Coolify le 1er septembre 2026,
puis d'OVH vers un VPS netcup ARM64 + Coolify le 6 décembre 2026. Les ressources
Render et OVH ne sont plus utilisées et ne constituent pas un repli : les
sauvegardes PostgreSQL sont le seul filet de sécurité.

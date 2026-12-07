# Scripts de l'hôte

Ces scripts tournent sur le **VPS lui-même**, pas dans le conteneur applicatif.
Ne pas les confondre avec `build.sh`, `migrate.sh` et `start.sh` à la racine,
qui sont exécutés par l'image Docker.

## `eebc-docker-firewall.sh`

Ferme les ports publiés par Docker. `ufw` ne peut pas le faire : Docker écrit
ses propres règles et court-circuite la chaîne `INPUT` que filtre `ufw`.

| Ports | Règle |
| --- | --- |
| 8000, 6001, 6002, 8080 | fermés à Internet ; accès par tunnel SSH |
| 80/tcp, 443/tcp, 443/udp | ouverts aux seules plages publiées par Cloudflare |

Installation sur le VPS :

```bash
install -m 0755 deploy/eebc-docker-firewall.sh /usr/local/sbin/eebc-docker-firewall.sh
systemctl enable --now eebc-docker-firewall.service
```

L'unité systemd attendue :

```ini
[Unit]
Description=Pare-feu des ports publiés par Docker (EEBC)
After=docker.service
Requires=docker.service

[Service]
Type=oneshot
ExecStart=/usr/local/sbin/eebc-docker-firewall.sh
RemainAfterExit=yes

[Install]
WantedBy=multi-user.target
```

Elle doit être rejouée après chaque redémarrage de Docker, qui vide
`DOCKER-USER`.

> **Avant de repasser le DNS Cloudflare en « DNS only » (nuage gris), lancer
> `eebc-docker-firewall.sh off`.** Sinon le challenge HTTP-01 de Let's Encrypt
> arriverait en direct et serait rejeté : le certificat ne se renouvellerait
> plus.

Détails et justification : [../DEPLOY_COOLIFY.md](../DEPLOY_COOLIFY.md) section 0.

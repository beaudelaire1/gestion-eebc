#!/usr/bin/env bash
# Pare-feu des ports publies par Docker sur le VPS EEBC.
#
# Pourquoi ce script existe : ufw ne protege pas les ports publies par Docker.
# Docker ecrit ses propres regles et court-circuite la chaine INPUT que filtre
# ufw. DOCKER-USER est la seule chaine que Docker ne reecrit pas au demarrage
# d'un conteneur, donc la seule ou un filtrage tient.
#
# Le filtrage porte sur --ctorigdstport, le port AVANT traduction d'adresse :
# dans DOCKER-USER le paquet est deja DNATe vers le port interne du conteneur,
# donc --dport y designerait le port du conteneur et non celui du VPS.
#
# Deux volets :
#   1. Ports d'administration (8000, 6001, 6002, 8080) : fermes a Internet.
#      Ils restent accessibles par tunnel SSH (voir ~/.ssh/config, eebc-netcup).
#   2. Ports web (80 tcp, 443 tcp et udp) : ouverts aux SEULES plages publiees
#      par Cloudflare. Sans ce filtrage, l'origine repond en direct et
#      l'en-tete CF-Connecting-IP devient falsifiable : n'importe qui peut se
#      declarer n'importe quelle IP et contourner le rate limiting.
#      Le 443/udp compte : Traefik publie HTTP/3, un filtrage TCP seul laisse
#      le contournement ouvert en QUIC.
#
# Usage :
#   eebc-docker-firewall.sh          applique les regles
#   eebc-docker-firewall.sh off      retire le filtrage web (garde l'admin)
#
# ATTENTION : avant de repasser le DNS Cloudflare en « DNS only » (nuage gris),
# lancer « eebc-docker-firewall.sh off ». Sinon le challenge HTTP-01 de
# Let's Encrypt, qui arriverait alors en direct, serait rejete et le
# renouvellement du certificat echouerait.

set -o nounset
set -o pipefail

CACHE_DIR=/var/lib/eebc
PORTS_ADMIN="8000 6001 6002 8080"
CHAIN=EEBC-WEB

IF=$(ip route show default | awk '{print $5; exit}')
[ -n "${IF:-}" ] || { echo "interface par defaut introuvable" >&2; exit 1; }

# --- Plages Cloudflare de secours ------------------------------------------
# Utilisees seulement si le telechargement echoue ET qu'aucun cache n'existe,
# par exemple au demarrage avant que le reseau soit pret.
FALLBACK_V4="173.245.48.0/20 103.21.244.0/22 103.22.200.0/22 103.31.4.0/22
141.101.64.0/18 108.162.192.0/18 190.93.240.0/20 188.114.96.0/20
197.234.240.0/22 198.41.128.0/17 162.158.0.0/15 104.16.0.0/13
104.24.0.0/14 172.64.0.0/13 131.0.72.0/22"
FALLBACK_V6="2400:cb00::/32 2606:4700::/32 2803:f800::/32 2405:b500::/32
2405:8100::/32 2a06:98c0::/29 2c0f:f248::/32"

# Reseaux internes : un conteneur qui appelle le site par l'IP du VPS traverse
# aussi DOCKER-USER. Sans ces exceptions, les healthchecks casseraient.
LOCAL_V4="127.0.0.0/8 10.0.0.0/8 172.16.0.0/12 192.168.0.0/16"
LOCAL_V6="::1/128 fc00::/7 fe80::/10"

# Recupere une liste de plages : telechargement, sinon cache, sinon secours.
# Un garde-fou sur le nombre de lignes evite d'installer une reponse tronquee
# ou une page d'erreur a la place des plages.
obtenir_plages() {
    local version="$1" minimum="$2" secours="$3"
    local cache="$CACHE_DIR/cloudflare-ips-v$version"
    local recu

    recu=$(curl -sS --max-time 10 --fail \
                "https://www.cloudflare.com/ips-v$version" 2>/dev/null \
           | tr -d '\r' | grep -E '^[0-9a-fA-F.:]+/[0-9]+$' || true)

    if [ "$(printf '%s\n' "$recu" | grep -c .)" -ge "$minimum" ]; then
        mkdir -p "$CACHE_DIR"
        printf '%s\n' "$recu" > "$cache"
        printf '%s\n' "$recu"
        return
    fi

    if [ -s "$cache" ]; then
        cat "$cache"
        return
    fi

    printf '%s\n' "$secours" | tr ' ' '\n' | grep -E '^[0-9a-fA-F.:]+/[0-9]+$'
}

# --- Volet 1 : ports d'administration, fermes a Internet -------------------
for PORT in $PORTS_ADMIN; do
    for BIN in iptables ip6tables; do
        "$BIN" -C DOCKER-USER -i "$IF" -p tcp -m conntrack \
               --ctorigdstport "$PORT" -j DROP 2>/dev/null && continue
        "$BIN" -I DOCKER-USER -i "$IF" -p tcp -m conntrack \
               --ctorigdstport "$PORT" -j DROP 2>/dev/null || true
    done
done

# --- Retrait du filtrage web, sur demande ----------------------------------
retirer_filtrage_web() {
    local bin
    for bin in iptables ip6tables; do
        while "$bin" -C DOCKER-USER -i "$IF" -p tcp -m conntrack \
                     --ctorigdstport 80 -j "$CHAIN" 2>/dev/null; do
            "$bin" -D DOCKER-USER -i "$IF" -p tcp -m conntrack \
                   --ctorigdstport 80 -j "$CHAIN" || break
        done
        local proto
        for proto in tcp udp; do
            while "$bin" -C DOCKER-USER -i "$IF" -p "$proto" -m conntrack \
                         --ctorigdstport 443 -j "$CHAIN" 2>/dev/null; do
                "$bin" -D DOCKER-USER -i "$IF" -p "$proto" -m conntrack \
                       --ctorigdstport 443 -j "$CHAIN" || break
            done
        done
        "$bin" -F "$CHAIN" 2>/dev/null || true
        "$bin" -X "$CHAIN" 2>/dev/null || true
    done
}

if [ "${1:-}" = "off" ]; then
    retirer_filtrage_web
    echo "Filtrage web retire : 80 et 443 repondent a tout Internet."
    echo "Ports d'administration toujours fermes."
    exit 0
fi

# --- Volet 2 : ports web, restreints aux plages Cloudflare -----------------
# La chaine dediee rend l'ordre des regles explicite : on ne depend pas de
# l'ordre d'insertion dans DOCKER-USER, que Docker peut remanier.
appliquer_filtrage_web() {
    local bin="$1" plages="$2" locaux="$3" cidr
    local nb
    nb=$(printf '%s\n' "$plages" | grep -c . || true)
    [ "$nb" -ge 1 ] || { echo "$bin : aucune plage, filtrage web ignore" >&2; return 1; }

    "$bin" -N "$CHAIN" 2>/dev/null || true
    "$bin" -F "$CHAIN"

    # Les paquets d'une connexion deja etablie passent sans nouvel examen.
    "$bin" -A "$CHAIN" -m conntrack --ctstate ESTABLISHED,RELATED -j RETURN

    for cidr in $locaux; do
        "$bin" -A "$CHAIN" -s "$cidr" -j RETURN 2>/dev/null || true
    done
    for cidr in $plages; do
        "$bin" -A "$CHAIN" -s "$cidr" -j RETURN 2>/dev/null || true
    done
    "$bin" -A "$CHAIN" -j DROP

    # Branchement depuis DOCKER-USER, idempotent.
    local regle
    for regle in "tcp 80" "tcp 443" "udp 443"; do
        set -- $regle
        "$bin" -C DOCKER-USER -i "$IF" -p "$1" -m conntrack \
               --ctorigdstport "$2" -j "$CHAIN" 2>/dev/null && continue
        "$bin" -I DOCKER-USER -i "$IF" -p "$1" -m conntrack \
               --ctorigdstport "$2" -j "$CHAIN"
    done
    echo "$bin : $nb plages Cloudflare autorisees sur 80 et 443."
}

PLAGES_V4=$(obtenir_plages 4 5 "$FALLBACK_V4")
PLAGES_V6=$(obtenir_plages 6 3 "$FALLBACK_V6")

appliquer_filtrage_web iptables  "$PLAGES_V4" "$LOCAL_V4" || true
appliquer_filtrage_web ip6tables "$PLAGES_V6" "$LOCAL_V6" || true

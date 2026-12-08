#!/usr/bin/env bash
# =============================================================================
# Copie chiffrée hors site d'une sauvegarde PostgreSQL Coolify
# =============================================================================
#
# À exécuter sur le VPS, en cron root, APRÈS la sauvegarde planifiée de Coolify.
# Le script ne produit pas de dump : il reprend le dernier dump écrit par
# Coolify dans /data/coolify/backups, le chiffre, puis l'envoie sur un stockage
# S3 compatible.
#
# Pourquoi ce script existe
# -------------------------
# Coolify sait planifier le dump et le copier vers S3, mais sa copie S3 n'est
# pas chiffrée côté client : le dump arrive lisible chez l'hébergeur du bucket.
# La base EEBC contient des données membres, dont des mineurs. Un dump en clair
# chez un tiers est une fuite en attente d'un bucket mal configuré ou d'une clé
# d'accès perdue.
#
# Ce que ce chiffrement protège, et ce qu'il ne protège pas
# ---------------------------------------------------------
# Protège : la copie distante. Qui obtient le fichier sans la passphrase n'a
#   qu'un bloc illisible.
# Ne protège pas : le VPS lui-même. La passphrase doit être lisible par le cron
#   pour tourner sans surveillance, donc un attaquant qui obtient root sur le
#   VPS obtient aussi la passphrase. Le chiffrement déplace le risque du
#   stockage tiers vers le VPS ; il ne le supprime pas.
#
# Conserver la passphrase AILLEURS que sur le VPS et que dans le bucket
# (gestionnaire de mots de passe). Passphrase perdue = sauvegardes perdues.
#
# Variables d'environnement requises (jamais dans le dépôt) :
#   BACKUP_PASSPHRASE          Passphrase de chiffrement.
#   BACKUP_S3_BUCKET           Nom du bucket de destination.
#   AWS_ACCESS_KEY_ID          Clé d'accès du bucket de sauvegarde.
#   AWS_SECRET_ACCESS_KEY      Secret associé.
# Optionnelles :
#   BACKUP_S3_ENDPOINT         Endpoint S3 compatible (non AWS).
#   BACKUP_S3_PREFIX           Préfixe d'objet (défaut eebc/postgres).
#   AWS_DEFAULT_REGION         Région (défaut us-east-1).
#   COOLIFY_BACKUP_DIR         Répertoire source (défaut /data/coolify/backups).
#   BACKUP_REMOTE_RETENTION_DAYS  Rétention distante en jours (défaut 90).
#
# Voir docs/SAUVEGARDE_RESTAURATION.md
# =============================================================================

set -o errexit
set -o nounset
set -o pipefail

COOLIFY_BACKUP_DIR="${COOLIFY_BACKUP_DIR:-/data/coolify/backups}"
BACKUP_S3_PREFIX="${BACKUP_S3_PREFIX:-eebc/postgres}"
RETENTION_DAYS="${BACKUP_REMOTE_RETENTION_DAYS:-90}"
export AWS_DEFAULT_REGION="${AWS_DEFAULT_REGION:-us-east-1}"

DUMP=""
DRY_RUN=0

while [[ $# -gt 0 ]]; do
    case "$1" in
        --dump) DUMP="$2"; shift 2 ;;
        --dry-run) DRY_RUN=1; shift ;;
        -h|--help)
            sed -n '2,45p' "$0" | sed 's/^# \{0,1\}//'
            exit 0 ;;
        *) echo "Option inconnue : $1" >&2; exit 2 ;;
    esac
done

# Un échec de sauvegarde doit être bruyant : le code de retour non nul est ce
# que le cron et la supervision observent.
fail() { echo "ERREUR SAUVEGARDE EEBC: $*" >&2; exit 1; }

[[ -n "${BACKUP_PASSPHRASE:-}" ]] || fail "BACKUP_PASSPHRASE est requis"
command -v openssl >/dev/null || fail "openssl est requis"

if [[ "$DRY_RUN" -eq 0 ]]; then
    [[ -n "${BACKUP_S3_BUCKET:-}" ]] || fail "BACKUP_S3_BUCKET est requis"
    command -v aws >/dev/null || fail "aws CLI est requis (apt install awscli)"
fi

# ---------------------------------------------------------------------------
# 1. Dump source : le plus récent produit par Coolify
#    Le chemin exact d'une exécution Coolify contient l'équipe, la base et le
#    nom d'exécution : on ne le reconstruit pas, on prend le fichier le plus
#    récent de l'arborescence.
# ---------------------------------------------------------------------------
if [[ -z "$DUMP" ]]; then
    [[ -d "$COOLIFY_BACKUP_DIR" ]] || fail "répertoire introuvable : $COOLIFY_BACKUP_DIR"
    DUMP="$(find "$COOLIFY_BACKUP_DIR" -type f \
        \( -name '*.dmp' -o -name '*.sql' -o -name '*.gz' -o -name '*.backup' \) \
        -printf '%T@ %p\n' 2>/dev/null | sort -rn | head -n1 | cut -d' ' -f2-)"
    [[ -n "$DUMP" ]] || fail "aucun dump trouvé dans $COOLIFY_BACKUP_DIR"
fi

[[ -f "$DUMP" ]] || fail "dump introuvable : $DUMP"

DUMP_SIZE="$(wc -c <"$DUMP")"
# Un dump PostgreSQL utile n'est jamais minuscule : refuser un fichier tronqué
# plutôt que d'archiver un fichier vide avec un code de retour 0.
[[ "$DUMP_SIZE" -ge 4096 ]] || fail "dump suspect (${DUMP_SIZE} octets) : $DUMP"

# L'âge du dump est un contrôle de fraîcheur : un cron qui chiffre et renvoie
# le même vieux fichier chaque nuit ressemble à une sauvegarde qui fonctionne.
if [[ -n "$(find "$DUMP" -mtime +2 2>/dev/null)" ]]; then
    fail "le dump le plus récent a plus de 2 jours : $DUMP. La sauvegarde
planifiée Coolify ne tourne probablement plus."
fi

echo "=== Copie chiffrée hors site ==="
echo "Dump source : $DUMP ($DUMP_SIZE octets)"

WORKDIR="$(mktemp -d)"
chmod 700 "$WORKDIR"
trap 'rm -rf "$WORKDIR"' EXIT

STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
BASENAME="$(basename "$DUMP")"
ENC="$WORKDIR/${STAMP}_${BASENAME}.enc"

# ---------------------------------------------------------------------------
# 2. Chiffrement
#    AES-256-CBC avec dérivation PBKDF2 : openssl est présent partout, sans
#    installation supplémentaire sur le VPS. Le nombre d'itérations élevé rend
#    une attaque par dictionnaire sur la passphrase coûteuse.
#    La passphrase passe par l'environnement, jamais en argument de commande
#    (la ligne de commande est lisible par tout utilisateur via /proc).
# ---------------------------------------------------------------------------
echo "--- Chiffrement (AES-256-CBC, PBKDF2)"
openssl enc -aes-256-cbc -salt -pbkdf2 -iter 600000 -md sha512 \
    -pass env:BACKUP_PASSPHRASE -in "$DUMP" -out "$ENC" \
    || fail "chiffrement impossible"

# ---------------------------------------------------------------------------
# 3. Contrôle de réversibilité AVANT envoi
#    Un fichier chiffré qui ne se déchiffre pas est un fichier perdu. On le
#    vérifie tout de suite, pendant que l'original est encore là.
# ---------------------------------------------------------------------------
echo "--- Contrôle de déchiffrement"
openssl enc -d -aes-256-cbc -pbkdf2 -iter 600000 -md sha512 \
    -pass env:BACKUP_PASSPHRASE -in "$ENC" -out "$WORKDIR/roundtrip" \
    || fail "le fichier chiffré ne se déchiffre pas"

if ! cmp -s "$DUMP" "$WORKDIR/roundtrip"; then
    fail "le déchiffrement ne redonne pas le dump d'origine"
fi
rm -f "$WORKDIR/roundtrip"
echo "Déchiffrement vérifié : identique à l'original"

if [[ "$DRY_RUN" -eq 1 ]]; then
    echo "--dry-run : pas d'envoi S3. Fichier chiffré : $(wc -c <"$ENC") octets"
    exit 0
fi

# ---------------------------------------------------------------------------
# 4. Envoi S3
# ---------------------------------------------------------------------------
S3_ARGS=()
if [[ -n "${BACKUP_S3_ENDPOINT:-}" ]]; then
    S3_ARGS+=(--endpoint-url "$BACKUP_S3_ENDPOINT")
fi

DEST="s3://${BACKUP_S3_BUCKET}/${BACKUP_S3_PREFIX}/$(basename "$ENC")"
echo "--- Envoi vers $DEST"
aws "${S3_ARGS[@]}" s3 cp "$ENC" "$DEST" --only-show-errors \
    || fail "envoi S3 impossible"

REMOTE_SIZE="$(aws "${S3_ARGS[@]}" s3api head-object \
    --bucket "$BACKUP_S3_BUCKET" \
    --key "${BACKUP_S3_PREFIX}/$(basename "$ENC")" \
    --query ContentLength --output text 2>/dev/null || echo 0)"
LOCAL_ENC_SIZE="$(wc -c <"$ENC")"
[[ "$REMOTE_SIZE" == "$LOCAL_ENC_SIZE" ]] \
    || fail "taille distante ($REMOTE_SIZE) différente de la locale ($LOCAL_ENC_SIZE)"
echo "Objet distant vérifié : $REMOTE_SIZE octets"

# ---------------------------------------------------------------------------
# 5. Rétention distante
#    Rétention distante volontairement plus longue que la rétention locale de
#    Coolify : une corruption ou une suppression de données découverte
#    tardivement doit encore avoir une copie saine en amont.
# ---------------------------------------------------------------------------
echo "--- Rétention distante : $RETENTION_DAYS jours"
CUTOFF="$(date -u -d "-${RETENTION_DAYS} days" +%Y-%m-%d)"
aws "${S3_ARGS[@]}" s3api list-objects-v2 \
    --bucket "$BACKUP_S3_BUCKET" \
    --prefix "${BACKUP_S3_PREFIX}/" \
    --query "Contents[?LastModified<='${CUTOFF}'].Key" \
    --output text 2>/dev/null | tr '\t' '\n' | while read -r key; do
        [[ -n "$key" && "$key" != "None" ]] || continue
        echo "  suppression : $key"
        aws "${S3_ARGS[@]}" s3api delete-object \
            --bucket "$BACKUP_S3_BUCKET" --key "$key" >/dev/null || true
    done

echo
echo "=== Copie chiffrée hors site terminée ==="
echo "$DEST"
echo
echo "Rappel : cette copie n'est une sauvegarde que si elle a été restaurée."
echo "Vérification : deploy/restore_postgres_check.sh --decrypt --dump <fichier>"

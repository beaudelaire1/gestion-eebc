#!/usr/bin/env bash
# =============================================================================
# Preuve mensuelle de récupérabilité : restaurer la DERNIÈRE copie hors site
# =============================================================================
#
# Télécharge le dump chiffré le plus récent depuis une destination S3 (la
# secondaire par défaut : c'est celle dont on a besoin quand tout le reste est
# perdu), le déchiffre et le restaure dans une base jetable avec
# restore_postgres_check.sh. Le « 0 » de la règle 3-2-1-1-0 : zéro erreur à la
# restauration, constatée et non supposée.
#
# Cron root, le 1er de chaque mois :
#   30 4 1 * * set -a; . /etc/eebc-backup.env; set +a; /usr/local/sbin/verify_offsite_backup.sh >> /var/log/eebc-backup.log 2>&1
#
# Variables :
#   EEBC_PG_CONTAINER          Conteneur PostgreSQL Coolify (obligatoire).
#   EEBC_WEB_CONTAINER         Conteneur web, pour vérifier le schéma Django.
#   VERIFY_DESTINATION         secondaire (défaut) ou principale.
#   BACKUP_RESTORE_HEALTHCHECK_URL  Sonde dédiée au contrôle de restauration.
#   + BACKUP_PASSPHRASE et les identifiants S3 de backup_encrypt_upload.sh.
# =============================================================================

set -o errexit
set -o nounset
set -o pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
RESTORE="${RESTORE_SCRIPT:-$HERE/restore_postgres_check.sh}"
DESTINATION="${VERIFY_DESTINATION:-secondaire}"
PREFIX="${BACKUP_S3_PREFIX:-eebc/postgres}"
HC="${BACKUP_RESTORE_HEALTHCHECK_URL:-}"

ping_hc() {
    [[ -n "$HC" ]] && command -v curl >/dev/null || return 0
    curl -fsS -m 10 --retry 3 --data-raw "${2:-}" "${HC%/}${1:-}" >/dev/null 2>&1 || true
}
fail() { echo "ÉCHEC CONTRÔLE DE RESTAURATION EEBC: $*" >&2; ping_hc /fail "$*"; exit 1; }

[[ -n "${EEBC_PG_CONTAINER:-}" ]] || fail "EEBC_PG_CONTAINER est requis"
[[ -n "${BACKUP_PASSPHRASE:-}" ]] || fail "BACKUP_PASSPHRASE est requis"
[[ -x "$RESTORE" ]] || fail "script de restauration introuvable : $RESTORE"
command -v aws >/dev/null || fail "aws CLI est requis"
command -v openssl >/dev/null || fail "openssl est requis"

case "$DESTINATION" in
    principale)
        BUCKET="${BACKUP_S3_BUCKET:?}"; ENDPOINT="${BACKUP_S3_ENDPOINT:-}"
        export AWS_ACCESS_KEY_ID="${AWS_ACCESS_KEY_ID:?}" AWS_SECRET_ACCESS_KEY="${AWS_SECRET_ACCESS_KEY:?}"
        export AWS_DEFAULT_REGION="${AWS_DEFAULT_REGION:-us-east-1}" ;;
    secondaire)
        BUCKET="${BACKUP_S3_SECONDARY_BUCKET:?}"; ENDPOINT="${BACKUP_S3_SECONDARY_ENDPOINT:-}"
        export AWS_ACCESS_KEY_ID="${BACKUP_S3_SECONDARY_ACCESS_KEY_ID:?}"
        export AWS_SECRET_ACCESS_KEY="${BACKUP_S3_SECONDARY_SECRET_ACCESS_KEY:?}"
        export AWS_DEFAULT_REGION="${BACKUP_S3_SECONDARY_REGION:-us-east-1}" ;;
    *) fail "VERIFY_DESTINATION doit valoir principale ou secondaire" ;;
esac

ARGS=()
[[ -n "$ENDPOINT" ]] && ARGS+=(--endpoint-url "$ENDPOINT")
# Comme pour l'envoi : pas de somme CRC imposée par l'AWS CLI 2.23+, que R2
# et d'autres stockages compatibles ne fournissent pas toujours. L'intégrité
# est contrôlée plus bas par l'empreinte sha256 du dump en clair.
export AWS_REQUEST_CHECKSUM_CALCULATION=when_required
export AWS_RESPONSE_CHECKSUM_VALIDATION=when_required

ping_hc /start
KEY="$(aws "${ARGS[@]}" s3api list-objects-v2 --bucket "$BUCKET" --prefix "$PREFIX/" \
    --query 'sort_by(Contents, &LastModified)[-1].Key' --output text 2>/dev/null || true)"
[[ -n "$KEY" && "$KEY" != "None" ]] || fail "aucun dump trouvé dans s3://$BUCKET/$PREFIX/"

WORKDIR="$(mktemp -d)"; chmod 700 "$WORKDIR"
trap 'rm -rf "$WORKDIR"' EXIT
LOCAL="$WORKDIR/$(basename "$KEY")"

echo "=== Contrôle de restauration : s3://$BUCKET/$KEY ($DESTINATION) ==="
aws "${ARGS[@]}" s3 cp "s3://$BUCKET/$KEY" "$LOCAL" --only-show-errors || fail "téléchargement impossible"

# AES-CBC n'authentifie pas le contenu : un fichier altéré peut se déchiffrer
# et même se restaurer. L'empreinte du dump en clair, jointe à l'envoi, est
# comparée avant toute restauration.
EXPECTED_SHA256="$(aws "${ARGS[@]}" s3api head-object --bucket "$BUCKET" --key "$KEY" \
    --query Metadata.sha256 --output text 2>/dev/null || true)"
[[ "$EXPECTED_SHA256" =~ ^[0-9a-f]{64}$ ]] \
    || fail "empreinte sha256 absente des métadonnées de $KEY"

PLAIN="${LOCAL%.enc}"
[[ "$PLAIN" != "$LOCAL" ]] || PLAIN="$LOCAL.plain"
openssl enc -d -aes-256-cbc -pbkdf2 -iter 600000 -md sha512 \
    -pass env:BACKUP_PASSPHRASE -in "$LOCAL" -out "$PLAIN" \
    || fail "déchiffrement impossible de $KEY"
rm -f "$LOCAL"
ACTUAL_SHA256="$(sha256sum "$PLAIN" | cut -d' ' -f1)"
[[ "$ACTUAL_SHA256" == "$EXPECTED_SHA256" ]] \
    || fail "empreinte différente pour $KEY : la sauvegarde est altérée"
echo "Empreinte sha256 conforme : $ACTUAL_SHA256"

DJANGO_ARGS=()
[[ -n "${EEBC_WEB_CONTAINER:-}" ]] && DJANGO_ARGS=(--django-container "$EEBC_WEB_CONTAINER")

STARTED="$(date +%s)"
"$RESTORE" --dump "$PLAIN" --container "$EEBC_PG_CONTAINER" \
    --target-db eebc_restore_monthly "${DJANGO_ARGS[@]}" \
    || fail "la restauration de $KEY a échoué"
ELAPSED="$(( $(date +%s) - STARTED ))"

echo "Restauration vérifiée en ${ELAPSED} s : $KEY"
ping_hc "" "restauration OK $KEY en ${ELAPSED}s"

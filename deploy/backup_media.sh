#!/usr/bin/env bash
# =============================================================================
# Sauvegarde hors site des médias EEBC (photos, pièces jointes, PDF)
# =============================================================================
#
# À exécuter sur le VPS, en cron root, chaque nuit. Le conteneur web produit une
# archive de tous les médias référencés par la base (commande Django
# export_media_archive, qui lit Cloudinary ou S3 selon MEDIA_STORAGE_BACKEND).
# L'archive est gardée localement, puis chiffrée et envoyée vers les DEUX
# destinations S3 par backup_encrypt_upload.sh --kind media.
#
# Variables (dans /etc/eebc-backup.env, comme pour la base) :
#   EEBC_WEB_CONTAINER         Nom du conteneur web Coolify (obligatoire :
#                              docker ps --format '{{.Names}}' | grep web).
#   MEDIA_BACKUP_DIR           Copie locale (défaut /var/backups/eebc/media).
#   MEDIA_LOCAL_KEEP           Archives locales conservées (défaut 3).
#   + toutes les variables de backup_encrypt_upload.sh.
#
# Voir docs/SAUVEGARDE_RESTAURATION.md § 3 et § 4.4.
# =============================================================================

set -o errexit
set -o nounset
set -o pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
UPLOAD="${UPLOAD_SCRIPT:-$HERE/backup_encrypt_upload.sh}"
MEDIA_BACKUP_DIR="${MEDIA_BACKUP_DIR:-/var/backups/eebc/media}"
MEDIA_LOCAL_KEEP="${MEDIA_LOCAL_KEEP:-3}"

fail() {
    echo "ERREUR SAUVEGARDE MÉDIAS EEBC: $*" >&2
    if [[ -n "${BACKUP_MEDIA_HEALTHCHECK_URL:-}" ]] && command -v curl >/dev/null; then
        curl -fsS -m 10 --retry 3 --data-raw "$*" "${BACKUP_MEDIA_HEALTHCHECK_URL%/}/fail" >/dev/null 2>&1 || true
    fi
    exit 1
}

[[ -n "${EEBC_WEB_CONTAINER:-}" ]] || fail "EEBC_WEB_CONTAINER est requis"
[[ -x "$UPLOAD" ]] || fail "script d'envoi introuvable : $UPLOAD"
command -v docker >/dev/null || fail "docker est requis"

install -d -m 0700 "$MEDIA_BACKUP_DIR"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
ARCHIVE="$MEDIA_BACKUP_DIR/eebc_media_${STAMP}.tar.gz"
PARTIAL="$ARCHIVE.partial"
trap 'rm -f "$PARTIAL"' EXIT

echo "=== Export des médias depuis $EEBC_WEB_CONTAINER ==="
# --strict : un média référencé mais illisible est un incident à voir, pas un
# détail à taire. L'archive partielle n'est alors pas publiée.
docker exec "$EEBC_WEB_CONTAINER" python manage.py export_media_archive --output - --strict \
    > "$PARTIAL" || fail "export des médias en échec (voir la sortie ci-dessus)"

# Contrôle d'intégrité avant de publier : une archive tronquée ne se liste pas.
tar -tzf "$PARTIAL" MANIFEST.json >/dev/null 2>&1 || fail "archive illisible ou sans manifeste"
mv "$PARTIAL" "$ARCHIVE"
chmod 0600 "$ARCHIVE"
echo "Archive locale : $ARCHIVE ($(wc -c <"$ARCHIVE") octets)"

# Rotation locale : les N plus récentes restent pour une restauration rapide.
ls -1t "$MEDIA_BACKUP_DIR"/eebc_media_*.tar.gz 2>/dev/null | tail -n "+$((MEDIA_LOCAL_KEEP + 1))" \
    | while read -r old; do rm -f -- "$old"; echo "  rotation locale : $(basename "$old")"; done

"$UPLOAD" --source "$ARCHIVE" --kind media
